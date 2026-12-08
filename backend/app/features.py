"""Escalation features: one row per customer message, using only the past.

This is the ONE place features are defined. It is called by:
  - scripts/build_features.py  -> every message of every past conversation (training)
  - the API (step 5)           -> the conversation so far; use the last row (live)
Same code both ways = no "training/serving skew".

Point-in-time rule: the row for customer message k may only look at messages
sent at or before message k. Never the final outcome, never later messages,
never the simulator's hidden frustration.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np

from app.nlp.lexicon import count_category

PRIORITY_LEVEL = {"low": 0, "medium": 1, "high": 2, "critical": 3}
SLOPE_WINDOW = 5   # sentiment trend uses the last 5 customer messages

NUMERIC_FEATURES = [
    "msg_no", "minutes_since_start",
    "sentiment_now", "sentiment_change", "sentiment_mean", "sentiment_min", "sentiment_slope", "negative_share",
    "toxicity_now", "toxicity_max",
    "manager_hits", "threat_hits", "insult_hits", "profanity_hits",
    "caps_now", "caps_max",
    "typing_cps_now", "typing_cps_mean",
    "page_opens_now", "page_opens_change",
    "last_agent_delay_s", "mean_agent_delay_s", "max_agent_delay_s", "agent_changes",
    "purchases", "returns", "return_rate", "priority_level",
]
CATEGORICAL_FEATURES = ["issue_type", "product"]
FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES

# Plain-English names, shown to supervisors as the reasons behind a score.
FEATURE_LABELS = {
    "msg_no": "Number of messages so far",
    "minutes_since_start": "Conversation length in minutes",
    "sentiment_now": "Sentiment of latest message",
    "sentiment_change": "Sentiment drop since last message",
    "sentiment_mean": "Average sentiment",
    "sentiment_min": "Lowest sentiment so far",
    "sentiment_slope": "Sentiment trend over recent messages",
    "negative_share": "Share of negative messages",
    "toxicity_now": "Toxicity of latest message",
    "toxicity_max": "Highest toxicity so far",
    "manager_hits": "Asked for a manager",
    "threat_hits": "Threats to review, sue or cancel",
    "insult_hits": "Insults",
    "profanity_hits": "Profanity",
    "caps_now": "Capitals in latest message",
    "caps_max": "Most capitals so far",
    "typing_cps_now": "Typing speed of latest message",
    "typing_cps_mean": "Average typing speed",
    "page_opens_now": "Pages opened during the chat",
    "page_opens_change": "Pages opened since last message",
    "last_agent_delay_s": "Wait for last agent reply, in seconds",
    "mean_agent_delay_s": "Average agent reply time, in seconds",
    "max_agent_delay_s": "Longest agent reply time, in seconds",
    "agent_changes": "Times passed to another agent",
    "purchases": "Past purchases",
    "returns": "Past returns",
    "return_rate": "Return rate",
    "priority_level": "Ticket priority",
    "issue_type": "Issue type",
    "product": "Product",
}


@dataclass
class TicketContext:
    """What we know about the ticket when it opens (from the ticket_created webhook)."""
    issue_type: str
    product: str
    priority: str          # priority at creation, not after any later raise
    total_purchases: int
    total_returns: int


def _slope(values: list[float]) -> float:
    """Trend of the last few sentiment scores: negative = getting worse."""
    v = values[-SLOPE_WINDOW:]
    if len(v) < 2:
        return 0.0
    return float(np.polyfit(np.arange(len(v)), v, 1)[0])


def build_features(ticket: TicketContext, messages: list[dict]) -> list[dict]:
    """messages: the conversation in time order. Each dict needs sender, sent_at,
    agent_id, and for customer messages the scored columns (sentiment_score,
    sentiment_label, toxicity_score, abusive_keywords, caps_ratio,
    typing_speed_cps, page_open_count). Returns one dict per customer message."""
    rows: list[dict] = []
    sentiments, toxicities, caps, speeds = [], [], [], []
    keyword_hits: list[str] = []
    agent_delays: list[float] = []
    agents_seen: list[int] = []
    prev_pages = None
    waiting_since: datetime | None = None   # last customer message still awaiting an agent reply
    start = messages[0]["sent_at"] if messages else None

    for m in messages:
        if m["sender"] != "customer":
            aid = m.get("agent_id")
            if aid is not None and (not agents_seen or agents_seen[-1] != aid):
                agents_seen.append(aid)   # a new name in the chat = an agent change
            if waiting_since is not None:
                agent_delays.append((m["sent_at"] - waiting_since).total_seconds())
                waiting_since = None
            continue

        s = m.get("sentiment_score") or 0.0
        sentiments.append(s)
        toxicities.append(m.get("toxicity_score") or 0.0)
        caps.append(m.get("caps_ratio") or 0.0)
        if m.get("typing_speed_cps") is not None:
            speeds.append(m["typing_speed_cps"])
        keyword_hits += m.get("abusive_keywords") or []
        pages = m.get("page_open_count") or 0
        # Delay before this message counts only if the agent replied; an unanswered
        # previous message means the customer is still waiting right now.
        last_delay = agent_delays[-1] if agent_delays else 0.0
        if waiting_since is not None:
            last_delay = (m["sent_at"] - waiting_since).total_seconds()

        rows.append({
            "msg_no": len(sentiments),
            "minutes_since_start": (m["sent_at"] - start).total_seconds() / 60,
            "sentiment_now": s,
            "sentiment_change": s - sentiments[-2] if len(sentiments) > 1 else 0.0,
            "sentiment_mean": float(np.mean(sentiments)),
            "sentiment_min": min(sentiments),
            "sentiment_slope": _slope(sentiments),
            "negative_share": sum(x < -0.3 for x in sentiments) / len(sentiments),
            "toxicity_now": toxicities[-1],
            "toxicity_max": max(toxicities),
            "manager_hits": count_category(keyword_hits, "manager"),
            "threat_hits": count_category(keyword_hits, "threat"),
            "insult_hits": count_category(keyword_hits, "insult"),
            "profanity_hits": count_category(keyword_hits, "profanity"),
            "caps_now": caps[-1],
            "caps_max": max(caps),
            "typing_cps_now": m.get("typing_speed_cps") or 0.0,
            "typing_cps_mean": float(np.mean(speeds)) if speeds else 0.0,
            "page_opens_now": pages,
            "page_opens_change": pages - prev_pages if prev_pages is not None else 0,
            "last_agent_delay_s": last_delay,
            "mean_agent_delay_s": float(np.mean(agent_delays)) if agent_delays else 0.0,
            "max_agent_delay_s": max(agent_delays) if agent_delays else 0.0,
            "agent_changes": max(len(agents_seen) - 1, 0),
            "purchases": ticket.total_purchases,
            "returns": ticket.total_returns,
            "return_rate": ticket.total_returns / max(ticket.total_purchases, 1),
            "priority_level": PRIORITY_LEVEL.get(ticket.priority, 1),
            "issue_type": ticket.issue_type,
            "product": ticket.product,
        })
        prev_pages = pages
        waiting_since = m["sent_at"]
    return rows
