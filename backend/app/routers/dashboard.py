"""Read/write endpoints for the React dashboard.

Screen 1  GET  /api/tickets                 live table, highest risk first
Screen 2  GET  /api/tickets/{id}            conversation, risk over time, reasons
Screen 3  GET  /api/trends                  sentiment over time by agent or team
          GET  /api/alerts                  alert list; POST .../acknowledge, .../resolve
          GET  /api/settings, PUT /api/settings/alert-threshold
          POST /api/feedback                "this prediction was correct / wrong"
          GET  /api/model-report            test-set trade-offs per threshold, calibration

No login yet (deferred past v1): run it on a trusted network only.
"""
from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.config import ROOT
from app.db import get_conn
from app.pipeline import get_threshold
from app.realtime import hub
from app.schemas import FeedbackIn, ThresholdIn

router = APIRouter(prefix="/api", tags=["dashboard"])

# Features worth showing in the live table (from the latest risk score's inputs).
KEY_FEATURES = ["msg_no", "sentiment_min", "sentiment_slope", "toxicity_max", "caps_max",
                "page_opens_now", "last_agent_delay_s", "agent_changes", "return_rate"]


@router.get("/tickets")
async def live_tickets(conn: AsyncConnection = Depends(get_conn),
                       limit: int = Query(100, ge=1, le=500),
                       min_risk: float = Query(0, ge=0, le=100)):
    rows = await (await conn.execute("""
        SELECT t.id, t.external_id, t.current_risk AS risk, t.current_risk_at AS risk_at,
               t.issue_type, t.product, t.priority, t.status, t.created_at,
               c.name AS customer_name, c.total_purchases, c.total_returns,
               a.id AS agent_id, a.name AS agent_name, tm.name AS team_name,
               lm.sentiment_label, lm.sentiment_score, lm.sent_at AS last_message_at,
               r.top_reasons, r.features, rs.recent_scores,
               al.id AS open_alert_id
        FROM tickets t
        JOIN customers c ON c.id = t.customer_id
        LEFT JOIN agents a ON a.id = t.agent_id
        LEFT JOIN teams tm ON tm.id = a.team_id
        LEFT JOIN LATERAL (SELECT sentiment_label, sentiment_score, sent_at FROM messages
                           WHERE ticket_id = t.id AND sender = 'customer'
                           ORDER BY sent_at DESC LIMIT 1) lm ON true
        LEFT JOIN LATERAL (SELECT top_reasons, features FROM risk_scores
                           WHERE ticket_id = t.id ORDER BY created_at DESC LIMIT 1) r ON true
        LEFT JOIN LATERAL (SELECT array_agg(score ORDER BY created_at) AS recent_scores
                           FROM (SELECT score, created_at FROM risk_scores WHERE ticket_id = t.id
                                 ORDER BY created_at DESC LIMIT 12) last12) rs ON true
        LEFT JOIN alerts al ON al.ticket_id = t.id AND al.status = 'open'
        WHERE t.closed_at IS NULL AND coalesce(t.current_risk, 0) >= %s
        ORDER BY t.current_risk DESC NULLS LAST, t.created_at DESC
        LIMIT %s""", (min_risk, limit))).fetchall()
    for r in rows:
        feats = r.pop("features") or {}
        r["key_features"] = {k: feats.get(k) for k in KEY_FEATURES}
        # Oldest to newest, up to 12: drives the table's "move" figure and risk line.
        r["recent_scores"] = [float(x) for x in (r["recent_scores"] or [])]
    return {"threshold": await get_threshold(conn), "tickets": rows}


@router.get("/tickets/{ticket_id}")
async def ticket_detail(ticket_id: int, conn: AsyncConnection = Depends(get_conn)):
    ticket = await (await conn.execute("""
        SELECT t.*, c.name AS customer_name, c.email AS customer_email, c.age AS customer_age,
               c.total_purchases, c.total_returns, a.name AS agent_name, tm.name AS team_name
        FROM tickets t JOIN customers c ON c.id = t.customer_id
        LEFT JOIN agents a ON a.id = t.agent_id LEFT JOIN teams tm ON tm.id = a.team_id
        WHERE t.id = %s""", (ticket_id,))).fetchone()
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ticket not found")
    messages = await (await conn.execute("""
        SELECT m.id, m.sender, m.text, m.sent_at, m.agent_id, a.name AS agent_name,
               m.sentiment_label, m.sentiment_score, m.toxicity_score, m.abusive_keywords,
               m.caps_ratio, m.typing_speed_cps, m.page_open_count, m.sentiment_model_version
        FROM messages m LEFT JOIN agents a ON a.id = m.agent_id
        WHERE m.ticket_id = %s ORDER BY m.sent_at, m.id""", (ticket_id,))).fetchall()
    risk = await (await conn.execute("""
        SELECT id, message_id, score, created_at, top_reasons, model_version
        FROM risk_scores WHERE ticket_id = %s ORDER BY created_at""", (ticket_id,))).fetchall()
    alerts = await (await conn.execute(
        "SELECT * FROM alerts WHERE ticket_id = %s ORDER BY created_at", (ticket_id,))).fetchall()
    events = await (await conn.execute("""
        SELECT event_type, message_id, details, occurred_at FROM ticket_events
        WHERE ticket_id = %s ORDER BY occurred_at""", (ticket_id,))).fetchall()
    ticket.pop("description", None)
    return {"ticket": ticket, "messages": messages,
            "risk_history": [{k: r[k] for k in ("id", "message_id", "score", "created_at")} for r in risk],
            "latest_reasons": risk[-1]["top_reasons"] if risk else [],
            "alerts": alerts, "events": events, "threshold": await get_threshold(conn)}


@router.get("/trends")
async def trends(conn: AsyncConnection = Depends(get_conn),
                 group: Literal["agent", "team"] = "team",
                 bucket: Literal["day", "week"] = "week",
                 days: int = Query(90, ge=1, le=365)):
    """Average customer sentiment per period, per agent or team.

    Simplification: a message counts toward the ticket's current agent, even if
    an earlier agent handled that part of the chat."""
    group_id, group_name = ("a.id", "a.name") if group == "agent" else ("tm.id", "tm.name")
    base = f"""
        FROM messages m JOIN tickets t ON t.id = m.ticket_id
        JOIN agents a ON a.id = t.agent_id JOIN teams tm ON tm.id = a.team_id
        WHERE m.sender = 'customer' AND m.sentiment_score IS NOT NULL
          AND m.sent_at >= now() - make_interval(days => %s)"""
    points = await (await conn.execute(f"""
        SELECT {group_id} AS group_id, {group_name} AS group_name,
               date_trunc(%s, m.sent_at) AS period,
               round(avg(m.sentiment_score)::numeric, 3) AS avg_sentiment,
               count(*) AS messages,
               round(avg((m.sentiment_label = 'negative')::int)::numeric, 3) AS negative_share
        {base} GROUP BY 1, 2, 3 ORDER BY 2, 3""", (bucket, days))).fetchall()
    summary = await (await conn.execute(f"""
        SELECT {group_id} AS group_id, {group_name} AS group_name,
               count(*) AS tickets,
               round(avg((t.status = 'escalated')::int)::numeric, 3) AS escalation_rate,
               round(avg(t.csat)::numeric, 2) AS avg_csat
        FROM tickets t JOIN agents a ON a.id = t.agent_id JOIN teams tm ON tm.id = a.team_id
        WHERE t.created_at >= now() - make_interval(days => %s) AND t.closed_at IS NOT NULL
        GROUP BY 1, 2 ORDER BY 2""", (days,))).fetchall()
    series: dict[int, dict] = {}
    for p in points:
        s = series.setdefault(p["group_id"], {"group_id": p["group_id"], "group_name": p["group_name"], "points": []})
        s["points"].append({k: p[k] for k in ("period", "avg_sentiment", "messages", "negative_share")})
    return {"group": group, "bucket": bucket, "days": days,
            "series": list(series.values()), "summary": summary}


# ---------------------------------------------------------------- alerts

@router.get("/alerts")
async def list_alerts(conn: AsyncConnection = Depends(get_conn),
                      status_: Literal["open", "acknowledged", "resolved", "all"] = Query("open", alias="status"),
                      limit: int = Query(100, ge=1, le=500)):
    where = "" if status_ == "all" else "WHERE al.status = %(status)s"
    return await (await conn.execute(f"""
        SELECT al.*, t.external_id AS ticket_external_id, t.issue_type, t.product, t.current_risk,
               c.name AS customer_name, a.name AS agent_name
        FROM alerts al JOIN tickets t ON t.id = al.ticket_id JOIN customers c ON c.id = t.customer_id
        LEFT JOIN agents a ON a.id = t.agent_id
        {where} ORDER BY al.created_at DESC LIMIT %(limit)s""",
        {"status": status_, "limit": limit})).fetchall()


async def _set_alert_status(conn: AsyncConnection, alert_id: int, new: str, column: str) -> dict:
    alert = await (await conn.execute(f"""
        UPDATE alerts SET status = %s, {column} = now() WHERE id = %s
        RETURNING id, ticket_id, score, threshold, status, created_at, acknowledged_at, resolved_at""",
        (new, alert_id))).fetchone()
    if alert is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "alert not found")
    await conn.commit()
    await hub.broadcast({"type": "alert_updated", "alert": alert})
    return alert


@router.post("/alerts/{alert_id}/acknowledge")
async def acknowledge_alert(alert_id: int, conn: AsyncConnection = Depends(get_conn)):
    return await _set_alert_status(conn, alert_id, "acknowledged", "acknowledged_at")


@router.post("/alerts/{alert_id}/resolve")
async def resolve_alert(alert_id: int, conn: AsyncConnection = Depends(get_conn)):
    return await _set_alert_status(conn, alert_id, "resolved", "resolved_at")


# ---------------------------------------------------------------- settings & feedback

@router.get("/settings")
async def get_settings_api(conn: AsyncConnection = Depends(get_conn)):
    return {"alert_threshold": await get_threshold(conn)}


@router.put("/settings/alert-threshold")
async def set_threshold(body: ThresholdIn, conn: AsyncConnection = Depends(get_conn)):
    """Applies to the next scored message. Existing scores are not re-checked."""
    await conn.execute("""
        INSERT INTO app_settings (key, value, updated_at) VALUES ('alert_threshold', %s, now())
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()""",
        (Jsonb(body.value),))
    await conn.commit()
    await hub.broadcast({"type": "settings", "alert_threshold": body.value})
    return {"alert_threshold": body.value}


@router.post("/feedback", status_code=status.HTTP_201_CREATED)
async def feedback(body: FeedbackIn, conn: AsyncConnection = Depends(get_conn)):
    if body.target_type == "message_sentiment":
        if body.message_id is None:
            raise HTTPException(422, "message_id is required for message_sentiment feedback")
        target = await (await conn.execute(
            "SELECT sentiment_model_version AS v FROM messages WHERE id = %s", (body.message_id,))).fetchone()
    else:
        if body.alert_id is None:
            raise HTTPException(422, "alert_id is required for alert feedback")
        target = await (await conn.execute("""
            SELECT r.model_version AS v FROM alerts al LEFT JOIN risk_scores r ON r.id = al.risk_score_id
            WHERE al.id = %s""", (body.alert_id,))).fetchone()
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "target not found")
    row = await (await conn.execute("""
        INSERT INTO feedback (target_type, message_id, alert_id, verdict, corrected_label, model_version)
        VALUES (%s, %s, %s, %s, %s, %s) RETURNING id, created_at""",
        (body.target_type, body.message_id if body.target_type == "message_sentiment" else None,
         body.alert_id if body.target_type == "alert" else None,
         body.verdict, body.corrected_label, target["v"]))).fetchone()
    return {"feedback_id": row["id"], "model_version": target["v"]}


REPORT_PATH = ROOT / "data" / "processed" / "escalation_report.json"


@router.get("/model-report")
async def model_report():
    """What the threshold costs: catch rate, early warnings and false alarms, from training."""
    if not REPORT_PATH.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run scripts/train_escalation.py first")
    report = json.loads(REPORT_PATH.read_text())
    return {k: report.get(k) for k in ("tickets", "roc_auc", "thresholds", "calibration")}
