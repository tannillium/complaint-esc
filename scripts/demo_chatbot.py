"""A fake company chatbot for checking that ComplaintEsc works end to end.

It invents a few support conversations with the simulator and plays them back
to a running API through the real webhooks, the same calls a company's chatbot
would make:

    ticket-created  -> message-received (one per message) -> ticket-closed

Some customers start calm and some start angry, so you see risk rise and fall
on the dashboard and, usually, at least one alert. Resolved conversations are
closed at the end. Escalated ones stay open, as they would until a manager
steps in.

    uv run python scripts/demo_chatbot.py                       # API on port 8000
    uv run python scripts/demo_chatbot.py --api http://localhost:8003 --angry 2

Every run uses new ticket ids, so it never touches existing data.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]
from app.config import get_settings  # noqa: E402
from generate_synthetic import CSV, TEAMS, load_kaggle  # noqa: E402
from simulator.engine import Agent, TicketSeed, simulate  # noqa: E402
from simulator.text import clean_description  # noqa: E402

CUSTOMERS = ["Dana Wu", "Marcus Bell", "Priya Nair", "Tom Hale", "Aisha Khan", "Leo Brandt",
             "Grace Okafor", "Sven Larsen", "Rosa Diaz", "Kofi Mensah", "Nina Petrova", "Jake Moran"]
# Demo agents get their own ids so they never merge with the agents in the synthetic data.
AGENT_NAMES = ["Ines P.", "Tomas R.", "Mei L.", "Jonah K.", "Ada W.", "Ruben S.", "Lena H.", "Victor N."]


def team_for(issue: str) -> str:
    return next((team for team, (issues, _) in TEAMS.items() if issue in issues), "Technical Support")


def make_agents(rng: np.random.Generator) -> dict[str, list[Agent]]:
    """Two demo agents per team, each with a hidden skill like the simulator's agents."""
    names = iter(AGENT_NAMES)
    by_team, next_id = {}, 1
    for team_id, (team, (_, mean_skill)) in enumerate(TEAMS.items(), start=1):
        by_team[team] = []
        for _ in range(2):
            skill = float(np.clip(rng.normal(mean_skill, 0.12), 0.15, 0.95))
            by_team[team].append(Agent(next_id, next(names), team_id, skill))
            next_id += 1
    return by_team


def make_conversation(rng, row, angry: bool, agents_by_team, start):
    issue = "Refund request" if angry else row["issue_type"]
    team = team_for(issue)
    team_agents = agents_by_team[team]
    agent = min(team_agents, key=lambda a: a.skill) if angry else team_agents[rng.integers(len(team_agents))]
    seed = TicketSeed(
        product=row["product"], subject=row["subject"], issue_type=issue,
        priority="high" if angry else row["priority"], description=row["description"],
        temperament=0.97 if angry else float(rng.beta(2, 4)),
        total_returns=4 if angry else int(rng.integers(0, 3)))
    conv = simulate(seed, agent, team_agents, start, rng)
    return seed, team, conv


async def play(client, n, run_id, rng, seed, team, conv, pace, ids, lock):
    """Send one conversation through the webhooks, a message every `pace` seconds."""
    tid = f"demo-{run_id}-{n}"
    name = CUSTOMERS[n % len(CUSTOMERS)]
    agents = {a.id: a for agents in AGENT_ROSTER.values() for a in agents}
    first_agent = agents[conv.messages[1].agent_id] if len(conv.messages) > 1 else None
    tag = f"{name} · {seed.product}"

    # Timestamps keep the simulator's real gaps (agent delays are a model feature),
    # shifted so the conversation ends about now.
    shift = datetime.now(timezone.utc) - conv.closed_at

    def agent_json(a):
        return {"id": f"demo-agent-{a.id}", "name": a.name, "team": team}

    await asyncio.sleep(float(rng.uniform(0, pace * 2)))   # stagger the conversations
    r = await client.post("/webhooks/ticket-created", json={
        "ticket_id": tid, "product": seed.product, "issue_type": seed.issue_type, "subject": seed.subject,
        "description": seed.description, "priority": seed.priority, "channel": "chat",
        "created_at": (conv.messages[0].sent_at + shift).isoformat(),
        "agent": agent_json(first_agent) if first_agent else None,
        "customer": {"id": f"demo-cust-{run_id}-{n}", "name": name,
                     "total_purchases": int(rng.integers(1, 8)), "total_returns": seed.total_returns}})
    r.raise_for_status()
    async with lock:
        ids[tid] = (r.json()["ticket_id"], tag, conv)
    print(f"[{tag}] opened ticket {tid} ({seed.issue_type}, {seed.priority})")

    for i, m in enumerate(conv.messages, start=1):
        body = {"ticket_id": tid, "message_id": f"{tid}-m{i}", "sender": m.sender, "text": m.text,
                "sent_at": (m.sent_at + shift).isoformat()}
        if m.sender == "customer":
            body |= {"typing_duration_ms": m.typing_duration_ms, "page_open_count": m.page_open_count}
        else:
            body["agent"] = agent_json(agents[m.agent_id])
        (await client.post("/webhooks/message-received", json=body)).raise_for_status()
        who = "customer" if m.sender == "customer" else agents[m.agent_id].name
        print(f"[{tag}] {who}: {m.text}")
        await asyncio.sleep(pace)

    if conv.status == "resolved":
        await asyncio.sleep(pace)
        await client.post("/webhooks/ticket-closed", json={"ticket_id": tid, "status": "resolved", "csat": conv.csat})
        print(f"[{tag}] resolved and closed, CSAT {conv.csat}")
    else:
        print(f"[{tag}] {conv.status}: left open")


AGENT_ROSTER: dict[str, list[Agent]] = {}


async def main(args) -> int:
    rng = np.random.default_rng(args.seed)
    run_id = time.strftime("%H%M%S")
    AGENT_ROSTER.update(make_agents(rng))

    df = load_kaggle(CSV) if CSV.exists() else None
    if df is None:
        print(f"Kaggle CSV not found at {CSV}. See README Setup.", file=sys.stderr)
        return 1
    df = df[df["description"].notna()]
    df["description"] = [clean_description(d, p) for d, p in zip(df["description"], df["product"])]

    start = datetime.now(timezone.utc)
    convs = []
    for n in range(args.conversations):
        row = df.iloc[int(rng.integers(len(df)))]
        convs.append(make_conversation(rng, row, n < args.angry, AGENT_ROSTER, start))

    headers = {"X-Webhook-Secret": get_settings().webhook_secret}
    async with httpx.AsyncClient(base_url=args.api, headers=headers, timeout=30) as client:
        try:
            (await client.get("/api/settings")).raise_for_status()
        except httpx.HTTPError as e:
            print(f"Can't reach the API at {args.api}: {e}. Start it first (README: Run the API).", file=sys.stderr)
            return 1
        threshold = (await client.get("/api/settings")).json()["alert_threshold"]
        print(f"Sending {len(convs)} conversations to {args.api}, {args.angry} of them angry. "
              f"Alert threshold is {threshold}.\n")

        ids, lock = {}, asyncio.Lock()
        await asyncio.gather(*(play(client, n, run_id, rng, s, team, c, args.pace, ids, lock)
                               for n, (s, team, c) in enumerate(convs)))

        await asyncio.sleep(3)  # customer messages are scored in the background
        print("\nResult")
        alerts = 0
        for _tid, (internal, tag, conv) in ids.items():
            d = (await client.get(f"/api/tickets/{internal}")).json()
            scores = [float(h["score"]) for h in d["risk_history"]]
            alerts += len(d["alerts"])
            peak = max(scores) if scores else float("nan")
            flag = f"  {len(d['alerts'])} alert" if d["alerts"] else ""
            print(f"  {tag:<40} {len(scores):>2} scored · latest {scores[-1] if scores else 0:5.1f}"
                  f" · peak {peak:5.1f}{flag}  /tickets/{internal}")
        print(f"\n{alerts} alert(s) raised. Open the dashboard to see them.")
        if alerts == 0:
            print("No conversation crossed the threshold this time. Run again, or add --angry 3.")
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--api", default="http://localhost:8000", help="where the ComplaintEsc API runs")
    p.add_argument("--conversations", type=int, default=6, help="how many conversations to send")
    p.add_argument("--angry", type=int, default=2, help="how many of them start with a furious customer")
    p.add_argument("--pace", type=float, default=1.5, help="seconds between messages in one conversation")
    p.add_argument("--seed", type=int, default=None, help="fix the randomness to replay the same run")
    sys.exit(asyncio.run(main(p.parse_args())))
