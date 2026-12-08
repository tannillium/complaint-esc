"""Webhook payloads: the contract with the company's chatbot.

FastAPI validates every request against these models and answers 422 with
a clear message if a field is missing or wrong, before our code runs.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator


def _assume_utc(v: datetime | None) -> datetime | None:
    """A timestamp without a timezone is ambiguous; treat it as UTC."""
    if v is not None and v.tzinfo is None:
        return v.replace(tzinfo=timezone.utc)
    return v


class CustomerIn(BaseModel):
    id: str = Field(min_length=1, description="The company's customer id")
    name: str | None = None
    email: str | None = None
    age: int | None = Field(None, ge=0, le=130)
    gender: str | None = None
    total_purchases: int = Field(0, ge=0)
    total_returns: int = Field(0, ge=0)


class AgentIn(BaseModel):
    id: str = Field(min_length=1, description="The company's agent id")
    name: str
    team: str | None = None


class TicketCreated(BaseModel):
    """Webhook 1: a support conversation was opened."""
    ticket_id: str = Field(min_length=1)
    customer: CustomerIn
    agent: AgentIn | None = None
    product: str | None = None
    purchase_date: date | None = None
    issue_type: str | None = None
    subject: str | None = None
    description: str | None = None
    priority: Literal["low", "medium", "high", "critical"] = "medium"
    channel: str = "chat"
    created_at: datetime | None = None

    _utc = field_validator("created_at")(_assume_utc)


class MessageReceived(BaseModel):
    """Webhook 2: one chat message. Browser signals come from our JS snippet."""
    ticket_id: str = Field(min_length=1)
    message_id: str = Field(min_length=1, description="Unique per message; retries reuse it")
    sender: Literal["customer", "agent", "bot"]
    text: str = Field(min_length=1, max_length=5000)
    sent_at: datetime
    agent: AgentIn | None = None
    typing_duration_ms: int | None = Field(None, ge=0)
    page_open_count: int | None = Field(None, ge=0)

    _utc = field_validator("sent_at")(_assume_utc)


class TicketClosed(BaseModel):
    """Webhook 3: the conversation ended. Clears it from the live table."""
    ticket_id: str = Field(min_length=1)
    status: Literal["resolved", "closed", "escalated"] = "resolved"
    csat: int | None = Field(None, ge=1, le=5)
    closed_at: datetime | None = None

    _utc = field_validator("closed_at")(_assume_utc)


class ThresholdIn(BaseModel):
    value: float = Field(ge=0, le=100)


class FeedbackIn(BaseModel):
    """A supervisor says a prediction was right or wrong (fine-tuning labels)."""
    target_type: Literal["message_sentiment", "alert"]
    message_id: int | None = None
    alert_id: int | None = None
    verdict: Literal["correct", "wrong"]
    corrected_label: Literal["negative", "neutral", "positive"] | None = None
