"""Webhooks called by the company's chatbot.

POST /webhooks/ticket-created    -> upsert customer, agent, team, ticket
POST /webhooks/message-received  -> store the message; customer messages are scored in the background
POST /webhooks/ticket-closed     -> conversation over: leaves the live table, open alert resolved

All three need the X-Webhook-Secret header. All three are safe to retry.
"""
from __future__ import annotations

import hmac

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, status
from psycopg import AsyncConnection

from app.config import get_settings
from app.db import get_conn
from app.pipeline import process_customer_message
from app.realtime import hub
from app.schemas import AgentIn, MessageReceived, TicketClosed, TicketCreated


def check_secret(x_webhook_secret: str = Header(default="")) -> None:
    # compare_digest takes the same time whether the first or last character is
    # wrong, so an attacker can't guess the secret one character at a time.
    if not hmac.compare_digest(x_webhook_secret, get_settings().webhook_secret):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "bad or missing X-Webhook-Secret")


router = APIRouter(prefix="/webhooks", tags=["webhooks"], dependencies=[Depends(check_secret)])


async def upsert_agent(conn: AsyncConnection, agent: AgentIn) -> int:
    team_id = None
    if agent.team:
        team_id = (await (await conn.execute("""
            INSERT INTO teams (name) VALUES (%s)
            ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id""",
            (agent.team,))).fetchone())["id"]
    return (await (await conn.execute("""
        INSERT INTO agents (external_id, name, team_id) VALUES (%s, %s, %s)
        ON CONFLICT (external_id) DO UPDATE
          SET name = EXCLUDED.name, team_id = coalesce(EXCLUDED.team_id, agents.team_id)
        RETURNING id""", (agent.id, agent.name, team_id))).fetchone())["id"]


@router.post("/ticket-created", status_code=status.HTTP_200_OK)
async def ticket_created(body: TicketCreated, conn: AsyncConnection = Depends(get_conn)):
    c = body.customer
    customer_id = (await (await conn.execute("""
        INSERT INTO customers (external_id, name, email, age, gender, total_purchases, total_returns)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (external_id) DO UPDATE SET
          name = coalesce(EXCLUDED.name, customers.name), email = coalesce(EXCLUDED.email, customers.email),
          age = coalesce(EXCLUDED.age, customers.age), gender = coalesce(EXCLUDED.gender, customers.gender),
          total_purchases = EXCLUDED.total_purchases, total_returns = EXCLUDED.total_returns,
          updated_at = now()
        RETURNING id""", (c.id, c.name, c.email, c.age, c.gender, c.total_purchases,
                          c.total_returns))).fetchone())["id"]
    agent_id = await upsert_agent(conn, body.agent) if body.agent else None
    ticket = await (await conn.execute("""
        INSERT INTO tickets (external_id, customer_id, agent_id, product, purchase_date, issue_type,
                             subject, description, priority, channel, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, coalesce(%s, now()))
        ON CONFLICT (external_id) DO UPDATE SET
          agent_id = coalesce(EXCLUDED.agent_id, tickets.agent_id), priority = EXCLUDED.priority
        RETURNING id, (xmax = 0) AS created""",   # xmax = 0 means a fresh insert, not an update
        (body.ticket_id, customer_id, agent_id, body.product, body.purchase_date, body.issue_type,
         body.subject, body.description, body.priority, body.channel, body.created_at))).fetchone()
    await conn.commit()
    if ticket["created"]:
        await hub.broadcast({"type": "ticket_created", "ticket_id": ticket["id"]})
    return {"ticket_id": ticket["id"], "created": ticket["created"]}


@router.post("/message-received", status_code=status.HTTP_202_ACCEPTED)
async def message_received(body: MessageReceived, background: BackgroundTasks,
                           conn: AsyncConnection = Depends(get_conn)):
    ticket = await (await conn.execute(
        "SELECT id FROM tickets WHERE external_id = %s", (body.ticket_id,))).fetchone()
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"unknown ticket {body.ticket_id!r}: send ticket-created first")
    agent_id = await upsert_agent(conn, body.agent) if body.agent else None
    row = await (await conn.execute("""
        INSERT INTO messages (external_id, ticket_id, sender, agent_id, text, sent_at,
                              typing_duration_ms, page_open_count)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (external_id) DO NOTHING
        RETURNING id""", (body.message_id, ticket["id"], body.sender, agent_id, body.text,
                          body.sent_at, body.typing_duration_ms, body.page_open_count))).fetchone()
    if row is None:   # a retry of a message we already have
        existing = await (await conn.execute(
            "SELECT id FROM messages WHERE external_id = %s", (body.message_id,))).fetchone()
        return {"message_id": existing["id"], "duplicate": True}
    if agent_id is not None:   # the latest agent to reply now owns the ticket
        await conn.execute("UPDATE tickets SET agent_id = %s WHERE id = %s", (agent_id, ticket["id"]))
    await conn.commit()

    await hub.broadcast({"type": "message", "ticket_id": ticket["id"], "message": {
        "id": row["id"], "sender": body.sender, "text": body.text, "sent_at": body.sent_at,
        "agent_id": agent_id}})
    if body.sender == "customer":
        background.add_task(process_customer_message, row["id"])
    return {"message_id": row["id"], "duplicate": False, "scoring": body.sender == "customer"}


@router.post("/ticket-closed")
async def ticket_closed(body: TicketClosed, conn: AsyncConnection = Depends(get_conn)):
    ticket = await (await conn.execute("""
        UPDATE tickets SET status = %s, csat = coalesce(%s, csat),
               closed_at = coalesce(%s, closed_at, now())
        WHERE external_id = %s RETURNING id""",
        (body.status, body.csat, body.closed_at, body.ticket_id))).fetchone()
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown ticket {body.ticket_id!r}")
    alerts = await (await conn.execute("""
        UPDATE alerts SET status = 'resolved', resolved_at = now()
        WHERE ticket_id = %s AND status <> 'resolved'
        RETURNING id, ticket_id, score, threshold, status, created_at""", (ticket["id"],))).fetchall()
    await conn.commit()
    await hub.broadcast({"type": "ticket_updated", "ticket_id": ticket["id"], "status": body.status})
    for a in alerts:
        await hub.broadcast({"type": "alert_updated", "alert": a})
    return {"ticket_id": ticket["id"], "status": body.status, "alerts_resolved": len(alerts)}
