"""What happens after a customer message arrives (runs as a background task).

    1. Text models  -> sentiment, toxicity, keyword hits; plus caps ratio and typing speed
    2. Features     -> app.features.build_features on the conversation so far (last row)
    3. Risk model   -> 0-100 score + top reasons, saved to risk_scores and tickets.current_risk
    4. Alert        -> if score >= threshold and the ticket has no open alert
    5. Broadcast    -> push risk_updated (and alert_created) to every dashboard

The webhook answers the chatbot straight away (202 Accepted) and this runs
afterwards, so a slow model never makes the chatbot wait or retry.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections import defaultdict

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.db import pool
from app.features import TicketContext, build_features
from app.nlp.models import get_scorer
from app.nlp.text_stats import caps_ratio, typing_speed
from app.realtime import hub
from app.scoring import get_risk_model

log = logging.getLogger(__name__)

# Swappable in tests (a fake scorer avoids loading 1 GB of models).
text_scorer_factory = get_scorer
risk_model_factory = get_risk_model

# The GPU models are not safe to call from several threads at once.
_model_lock = threading.Lock()


def _score_text(text: str) -> dict:
    with _model_lock:
        return text_scorer_factory().score([text])[0]


def _predict(row: dict) -> dict:
    with _model_lock:
        return risk_model_factory().predict([row])[0]


async def get_threshold(conn: AsyncConnection) -> float:
    row = await (await conn.execute(
        "SELECT value FROM app_settings WHERE key = 'alert_threshold'")).fetchone()
    return float(row["value"]) if row else 70.0


# One lock per ticket: its messages are processed one at a time, in arrival
# order (asyncio locks are first-come, first-served). Different tickets still
# run in parallel. Without this, message 3's features could be computed before
# message 2's sentiment was saved, and the missing sentiment would count as 0.
_ticket_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)


async def process_customer_message(message_id: int) -> None:
    try:
        await _process(message_id)
    except Exception:
        # A background task has nobody to report to: log loudly instead.
        log.exception("scoring failed for message %s", message_id)


async def _score_and_store_text(conn: AsyncConnection, msg: dict) -> dict:
    """Text models (in a thread: they are slow, blocking code) -> messages row."""
    nlp = await asyncio.to_thread(_score_text, msg["text"])
    await conn.execute("""
        UPDATE messages SET sentiment_label=%s, sentiment_score=%s, sentiment_probs=%s,
               toxicity_score=%s, abusive_keywords=%s, sentiment_model_version=%s,
               toxicity_model_version=%s, caps_ratio=%s, typing_speed_cps=%s, scored_at=now()
        WHERE id=%s""",
        (nlp["sentiment_label"], nlp["sentiment_score"], Jsonb(nlp["sentiment_probs"]),
         nlp["toxicity_score"], nlp["abusive_keywords"], nlp["sentiment_model_version"],
         nlp["toxicity_model_version"], caps_ratio(msg["text"]),
         typing_speed(msg["text"], msg["typing_duration_ms"]), msg["id"]))
    return nlp


async def _process(message_id: int) -> None:
    async with pool().connection() as conn:
        msg = await (await conn.execute(
            "SELECT id, ticket_id, text, typing_duration_ms, sent_at FROM messages WHERE id = %s",
            (message_id,))).fetchone()
        if msg is None:
            return
        async with _ticket_locks[msg["ticket_id"]]:
            await _process_locked(conn, msg)


async def _process_locked(conn: AsyncConnection, msg: dict) -> None:
    message_id = msg["id"]
    # 1. Text models. Catch up first: any EARLIER customer message of this ticket
    #    that isn't scored yet (it arrived late, or its task failed) gets scored
    #    now, so this message's features never see a missing sentiment.
    earlier = await (await conn.execute("""
        SELECT id, text, typing_duration_ms FROM messages
        WHERE ticket_id = %s AND sender = 'customer' AND scored_at IS NULL
          AND (sent_at, id) < (%s, %s)
        ORDER BY sent_at, id""", (msg["ticket_id"], msg["sent_at"], message_id))).fetchall()
    for m in earlier:
        await _score_and_store_text(conn, m)
    nlp = await _score_and_store_text(conn, msg)

    # 2. Features: the conversation up to and including this message.
    ctx, conversation = await load_conversation(conn, msg["ticket_id"], up_to_message=message_id)
    rows = build_features(ctx, conversation)
    if not rows:
        return
    features = rows[-1]

    # 3. Risk.
    risk = await asyncio.to_thread(_predict, features)
    rs = await (await conn.execute("""
        INSERT INTO risk_scores (ticket_id, message_id, score, model_version, features, top_reasons)
        VALUES (%s, %s, %s, %s, %s, %s) RETURNING id, created_at""",
        (msg["ticket_id"], message_id, risk["score"], risk["model_version"],
         Jsonb(json.loads(json.dumps(features, default=str))), Jsonb(risk["top_reasons"])))).fetchone()
    # Only move current_risk forward in time (two messages may finish out of order).
    await conn.execute("""
        UPDATE tickets SET current_risk = %s, current_risk_at = %s
        WHERE id = %s AND (current_risk_at IS NULL OR current_risk_at <= %s)""",
        (risk["score"], rs["created_at"], msg["ticket_id"], rs["created_at"]))

    # 4. Alert. The unique index (one open alert per ticket) makes this safe
    #    even if two messages cross the threshold at the same moment.
    threshold = await get_threshold(conn)
    alert = None
    if risk["score"] >= threshold:
        alert = await (await conn.execute("""
            INSERT INTO alerts (ticket_id, risk_score_id, score, threshold) VALUES (%s, %s, %s, %s)
            ON CONFLICT (ticket_id) WHERE status = 'open' DO NOTHING
            RETURNING id, ticket_id, score, threshold, status, created_at""",
            (msg["ticket_id"], rs["id"], risk["score"], threshold))).fetchone()
    await conn.commit()

    # 5. Tell the dashboards (after commit, so what they fetch next is really there).
    await hub.broadcast({
        "type": "risk_updated", "ticket_id": msg["ticket_id"], "message_id": message_id,
        "score": risk["score"], "top_reasons": risk["top_reasons"], "at": rs["created_at"],
        "sentiment_label": nlp["sentiment_label"], "sentiment_score": nlp["sentiment_score"],
        "toxicity_score": nlp["toxicity_score"],
    })
    if alert:
        await hub.broadcast({"type": "alert_created", "alert": alert,
                             "top_reasons": risk["top_reasons"]})


async def load_conversation(conn: AsyncConnection, ticket_id: int,
                            up_to_message: int | None = None) -> tuple[TicketContext, list[dict]]:
    """The ticket's context and its messages in time order, optionally cut off at one message."""
    t = await (await conn.execute("""
        SELECT t.issue_type, t.product, c.total_purchases, c.total_returns,
               coalesce((SELECT e.details->>'from' FROM ticket_events e
                         WHERE e.ticket_id = t.id AND e.event_type = 'priority_raised'
                         ORDER BY e.occurred_at LIMIT 1), t.priority) AS initial_priority
        FROM tickets t JOIN customers c ON c.id = t.customer_id WHERE t.id = %s""",
        (ticket_id,))).fetchone()
    ctx = TicketContext(t["issue_type"], t["product"], t["initial_priority"],
                        t["total_purchases"], t["total_returns"])
    msgs = await (await conn.execute("""
        SELECT id, sender, agent_id, sent_at, sentiment_score, sentiment_label, toxicity_score,
               abusive_keywords, caps_ratio, typing_speed_cps, page_open_count
        FROM messages WHERE ticket_id = %s ORDER BY sent_at, id""", (ticket_id,))).fetchall()
    if up_to_message is not None:
        cut = next((i for i, m in enumerate(msgs) if m["id"] == up_to_message), len(msgs) - 1)
        msgs = msgs[: cut + 1]
    return ctx, msgs
