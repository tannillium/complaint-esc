"""The feature builder must never look into the future.

Row k computed on the full conversation must equal the last row computed on
the conversation cut off right after customer message k. That's exactly the
difference between training (full history) and live scoring (history so far).
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.features import TicketContext, build_features  # noqa: E402

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
CTX = TicketContext("Refund request", "iPhone", "high", total_purchases=4, total_returns=1)


def cust(sec, score, kw=(), caps=0.1, pages=1):
    return dict(sender="customer", sent_at=T0 + timedelta(seconds=sec), agent_id=None,
                sentiment_score=score, sentiment_label="neutral", toxicity_score=abs(min(score, 0)) / 2,
                abusive_keywords=list(kw), caps_ratio=caps, typing_speed_cps=4.0, page_open_count=pages)


def agent(sec, aid):
    return dict(sender="agent", sent_at=T0 + timedelta(seconds=sec), agent_id=aid)


CONV = [
    cust(0, 0.1), agent(60, 7),
    cust(90, -0.4, pages=3), agent(300, 7),
    cust(320, -0.7, kw=["insult:useless"], caps=0.4, pages=5), agent(500, 9),
    cust(520, -0.9, kw=["manager:speak to a manager"], caps=0.6, pages=8),
]


def test_one_row_per_customer_message():
    assert len(build_features(CTX, CONV)) == 4


def test_no_peeking_at_later_messages():
    full = build_features(CTX, CONV)
    customer_positions = [i for i, m in enumerate(CONV) if m["sender"] == "customer"]
    for k, pos in enumerate(customer_positions):
        live = build_features(CTX, CONV[: pos + 1])[-1]
        assert live == full[k], f"row {k} differs when later messages are hidden"


def test_values():
    rows = build_features(CTX, CONV)
    last = rows[-1]
    assert last["msg_no"] == 4
    assert last["sentiment_min"] == pytest.approx(-0.9)
    assert last["sentiment_slope"] < 0            # getting worse
    assert last["agent_changes"] == 1             # agent 7 -> agent 9
    assert last["max_agent_delay_s"] == 210       # 90s -> 300s
    assert last["manager_hits"] == 1 and last["insult_hits"] == 1
    assert last["page_opens_change"] == 3
    assert rows[0]["sentiment_change"] == 0 and rows[0]["last_agent_delay_s"] == 0


def test_unanswered_message_counts_as_waiting():
    # Customer sent two messages with no agent reply in between: the wait is live.
    rows = build_features(CTX, [cust(0, 0.0), cust(400, -0.5)])
    assert rows[1]["last_agent_delay_s"] == 400
