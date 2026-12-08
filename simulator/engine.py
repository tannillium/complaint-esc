"""Conversation simulator: turns one ticket into a multi-turn chat.

Every number here is a made-up assumption, chosen so the patterns are
plausible and learnable. The escalation model will learn THESE rules, not
real customer behaviour (see README "Data caveat").

The hidden state is `frustration` (0 = calm, 1 = furious). It drives
everything the dashboard can observe:

    frustration --> which text template is picked (so sentiment)
                --> CAPITALS and '!!!'
                --> typing speed and page/chat-open count
                --> chance of abuse, manager requests, priority raises

and it is pushed up or down by things the support side controls:

    slow agent reply  -> up        weak agent (low skill) -> up
    agent transfer    -> up        problem resolved       -> down
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np

from simulator import text as T

PRIORITIES = ["low", "medium", "high", "critical"]

# How much each ticket attribute shifts starting frustration.
ISSUE_SHIFT = {
    "Refund request": 0.10,
    "Cancellation request": 0.08,
    "Billing inquiry": 0.06,
    "Technical issue": 0.04,
    "Product inquiry": -0.02,
}
PRIORITY_SHIFT = {"low": -0.05, "medium": 0.0, "high": 0.06, "critical": 0.12}


@dataclass
class SimParams:
    max_customer_msgs: int = 12
    abuse_threshold: float = 0.8      # from config/models.yaml escalation.label
    transfer_prob: float = 0.06       # chance per turn that the chat is handed to another agent


@dataclass
class Agent:
    id: int
    name: str
    team_id: int
    skill: float                      # hidden, 0-1; good agents calm people down


@dataclass
class TicketSeed:
    """What we know when the ticket opens (real Kaggle columns + synthetic history)."""
    product: str
    subject: str
    issue_type: str
    priority: str
    description: str                  # raw Kaggle description
    temperament: float                # hidden per-customer frustration tendency, 0-1
    total_returns: int
    kaggle_csat: float | None = None  # random in Kaggle, used only as a small nudge


@dataclass
class SimMessage:
    sender: str                       # 'customer' | 'agent'
    text: str
    sent_at: datetime
    agent_id: int | None = None
    typing_duration_ms: int | None = None
    page_open_count: int | None = None
    sim_frustration: float | None = None


@dataclass
class SimEvent:
    event_type: str
    message_index: int                # index into Conversation.messages
    occurred_at: datetime
    details: dict | None = None


@dataclass
class Conversation:
    messages: list[SimMessage] = field(default_factory=list)
    events: list[SimEvent] = field(default_factory=list)
    status: str = "closed"            # 'resolved' | 'escalated' | 'closed' (gave up)
    escalation_reason: str | None = None
    escalated_at: datetime | None = None
    priority: str = "medium"          # final priority
    agent_id: int | None = None       # final agent
    csat: int | None = None

    @property
    def closed_at(self) -> datetime:
        return self.messages[-1].sent_at


def initial_frustration(seed: TicketSeed, rng: np.random.Generator) -> float:
    f = 0.7 * seed.temperament + 0.3 * rng.beta(2, 5)
    f += ISSUE_SHIFT.get(seed.issue_type, 0.0) + PRIORITY_SHIFT.get(seed.priority, 0.0)
    f += 0.03 * min(seed.total_returns, 5)
    if seed.kaggle_csat is not None and not math.isnan(seed.kaggle_csat):
        f += (3 - seed.kaggle_csat) * 0.03
    return float(np.clip(f, 0.01, 0.99))


def simulate(
    seed: TicketSeed,
    agent: Agent,
    team_agents: list[Agent],
    start: datetime,
    rng: np.random.Generator,
    params: SimParams = SimParams(),
) -> Conversation:
    conv = Conversation(priority=seed.priority, agent_id=agent.id)
    f = initial_frustration(seed, rng)
    t = start
    pages = 1 + int(rng.poisson(2 * f))
    fill = lambda tpl: T.fill(tpl, seed.product, seed.subject)  # noqa: E731
    used: set[str] = set()

    def pick(pool: list[str]) -> str:
        """Pick a template this conversation hasn't used yet (real people don't repeat word for word)."""
        fresh = [x for x in pool if x not in used] or pool
        choice = T.pick(rng, fresh)
        used.add(choice)
        return choice

    def customer_says(body: str, first: bool = False) -> int:
        nonlocal t, pages
        body = T.shout(body, f, rng)
        speed = float(np.clip(rng.normal(3.5 + 2.5 * f, 0.7), 1.2, 12.0))  # chars/sec
        typing_ms = int(len(body) / speed * 1000)
        if not first:
            t += timedelta(seconds=float(rng.lognormal(math.log(25), 0.6)))  # reading/thinking
            pages += int(rng.poisson(0.2 + 1.2 * f))   # reopening the chat or help pages
        t += timedelta(milliseconds=typing_ms)
        conv.messages.append(SimMessage(
            "customer", body, t, typing_duration_ms=typing_ms,
            page_open_count=pages, sim_frustration=round(f, 4)))
        return len(conv.messages) - 1

    def agent_says(body: str, delay_s: float) -> int:
        nonlocal t
        t += timedelta(seconds=delay_s)
        conv.messages.append(SimMessage("agent", body, t, agent_id=agent.id))
        return len(conv.messages) - 1

    def event(kind: str, idx: int, details: dict | None = None) -> None:
        conv.events.append(SimEvent(kind, idx, conv.messages[idx].sent_at, details))

    for turn in range(params.max_customer_msgs):
        # ---- customer message
        if turn == 0:
            body = T.clean_description(seed.description, seed.product)
            if f > 0.6:
                body += " " + fill(pick(T.customer_pool(f)))
        else:
            pool = T.customer_pool(f)
            if rng.random() < 0.10:  # people don't always sound like they feel
                pool = T.customer_pool(float(np.clip(f + rng.choice([-0.25, 0.25]), 0, 0.99)))
            body = fill(pick(pool))

        abuse = f > 0.65 and rng.random() < (f - 0.65) * 1.5
        manager = turn > 0 and f > 0.72 and rng.random() < (f - 0.72) * 1.6
        if abuse:
            body += " " + fill(pick(T.ABUSE))
        if manager:
            body += " " + fill(pick(T.MANAGER_REQUEST))
        idx = customer_says(body, first=(turn == 0))

        # ---- escalation triggers (the label's three conditions)
        reason = None
        if abuse:
            event("abuse", idx, {"frustration": round(f, 3)})
            if f >= params.abuse_threshold:
                reason = "abuse_with_frustration"
        if manager:
            event("manager_request", idx)
            reason = "manager_request"
        if reason is None and f > 0.72 and conv.priority != "critical" and rng.random() < 0.2:
            new = PRIORITIES[PRIORITIES.index(conv.priority) + 1]
            event("priority_raised", idx, {"from": conv.priority, "to": new})
            conv.priority = new
            reason = "priority_raised"
        if reason:
            conv.status, conv.escalation_reason, conv.escalated_at = "escalated", reason, conv.messages[idx].sent_at
            a = agent_says(fill(pick(T.AGENT_ESCALATE)), float(rng.lognormal(math.log(30), 0.5)))
            event("escalated", a, {"reason": reason})
            break

        # ---- agent reply
        delay = float(rng.lognormal(math.log(45 * (1.6 - agent.skill)), 0.7))
        transferred = turn > 0 and rng.random() < params.transfer_prob and len(team_agents) > 1
        if transferred:
            others = [a for a in team_agents if a.id != agent.id]
            agent = others[rng.integers(len(others))]
            conv.agent_id = agent.id
            delay += float(rng.lognormal(math.log(120), 0.5))
            a = agent_says(pick(T.AGENT_TRANSFER), delay)
            event("agent_change", a, {"to_agent_id": int(agent.id)})
            delay = float(rng.lognormal(math.log(20), 0.5))

        resolve = turn >= 1 and rng.random() < 0.13 + 0.30 * agent.skill - 0.25 * f
        a = agent_says(fill(pick(T.AGENT_RESOLVE if resolve else T.AGENT_REPLY)), delay)

        # ---- how this exchange changed the customer's mood
        f += 0.04 * math.log1p(delay / 60) + 0.08 * (0.55 - agent.skill) + rng.normal(0, 0.04)
        f += 0.06 if transferred else 0.0
        f += -0.25 if resolve else 0.005
        f = float(np.clip(f, 0.01, 0.99))

        if resolve:
            event("resolved", a)
            conv.status = "resolved"
            customer_says(fill(pick(T.THANKS if f < 0.5 else T.GRUDGING_THANKS)))
            break

    noise = rng.normal(0, 0.6)
    raw = (2 - 1.5 * f if conv.status == "escalated" else 5 - 4 * f) + noise
    conv.csat = int(np.clip(round(raw), 1, 5))
    return conv
