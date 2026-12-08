"""Build the synthetic training set on top of the Kaggle tickets and load it into Postgres.

Usage (from the project root):
    uv run python scripts/generate_synthetic.py --replace
    uv run python scripts/generate_synthetic.py --replace --limit 500   # quick test

What it does:
  1. Reads data/raw/customer_support_tickets.csv (real columns: product,
     issue type, subject, priority, channel, description, age, gender...).
  2. Creates teams and agents (synthetic, each agent has a hidden skill).
  3. Gives each customer a hidden temperament plus purchase/return history.
  4. Runs simulator.engine on every ticket to produce a timed chat, events
     and an outcome (resolved / escalated / gave up).
  5. Spreads tickets over the last --days days. A few (--live) are cut off
     mid-conversation and left open, so the dashboard has something live.
  6. Writes everything with COPY (fast bulk insert).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]
from app.config import get_settings  # noqa: E402
from simulator.engine import Agent, SimParams, TicketSeed, simulate  # noqa: E402

CSV = ROOT / "data" / "raw" / "customer_support_tickets.csv"
SCHEMA = ROOT / "backend" / "db" / "schema.sql"

# Which team handles which issue type. Each team has a different average
# agent skill, so the trends screen shows real differences between teams.
TEAMS = {
    "Billing & Payments": (["Billing inquiry", "Refund request"], 0.55),
    "Technical Support": (["Technical issue"], 0.59),
    "Customer Retention": (["Cancellation request"], 0.50),
    "Product Advice": (["Product inquiry"], 0.60),
}
FIRST_NAMES = ["Aarav", "Maya", "Liam", "Sofia", "Noah", "Zara", "Ethan", "Priya", "Lucas",
               "Amara", "Kenji", "Elena", "Omar", "Chloe", "Ravi", "Isla", "Mateo", "Hana",
               "Daniel", "Leah", "Arjun", "Nora", "Felix", "Yara"]


def load_kaggle(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    df = df.rename(columns={
        "Ticket ID": "kaggle_id", "Customer Name": "name", "Customer Email": "email",
        "Customer Age": "age", "Customer Gender": "gender", "Product Purchased": "product",
        "Date of Purchase": "purchase_date", "Ticket Type": "issue_type",
        "Ticket Subject": "subject", "Ticket Description": "description",
        "Ticket Priority": "priority", "Ticket Channel": "channel",
        "Customer Satisfaction Rating": "csat",
    })
    df["priority"] = df["priority"].str.lower()
    df["channel"] = df["channel"].str.lower()
    df["email"] = df["email"].str.lower().str.strip()
    return df


def build_agents(rng: np.random.Generator) -> tuple[list[tuple], dict[str, list[Agent]]]:
    teams, by_issue, agent_id, names = [], {}, 0, iter(rng.permutation(FIRST_NAMES))
    for team_id, (team, (issues, mean_skill)) in enumerate(TEAMS.items(), start=1):
        teams.append((team_id, team))
        members = []
        for _ in range(6):
            agent_id += 1
            skill = float(np.clip(rng.normal(mean_skill, 0.12), 0.15, 0.95))
            name = f"{next(names)} {chr(65 + rng.integers(26))}."
            members.append(Agent(agent_id, name, team_id, skill))
        for issue in issues:
            by_issue[issue] = members
    return teams, by_issue


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42, help="same seed = same data")
    ap.add_argument("--days", type=int, default=90, help="spread tickets over this many days")
    ap.add_argument("--live", type=int, default=120, help="tickets left open mid-conversation")
    ap.add_argument("--limit", type=int, help="only use the first N tickets (testing)")
    ap.add_argument("--replace", action="store_true", help="wipe ALL existing data first")
    args = ap.parse_args()

    rng = np.random.default_rng(args.seed)
    label_cfg = get_settings().models["escalation"]["label"]
    params = SimParams(abuse_threshold=label_cfg["abuse_frustration_threshold"])
    now = datetime.now(timezone.utc).replace(microsecond=0)

    df = load_kaggle(CSV)
    if args.limit:
        df = df.head(args.limit)
    teams, agents_by_issue = build_agents(rng)

    # ---- customers: one per email, with a hidden temperament shared by all their tickets
    customers, cust_of_email = [], {}
    for cid, (email, g) in enumerate(df.groupby("email", sort=False), start=1):
        temperament = float(rng.beta(2, 5))
        purchases = len(g) + int(rng.poisson(2))
        returns = int(rng.binomial(purchases, 0.05 + 0.3 * temperament))
        row = g.iloc[0]
        customers.append(dict(id=cid, external_id=email, name=row["name"], email=email,
                              age=int(row["age"]), gender=row["gender"],
                              total_purchases=purchases, total_returns=returns,
                              temperament=temperament))
        cust_of_email[email] = customers[-1]

    live_idx = set(rng.choice(len(df), size=min(args.live, len(df)), replace=False).tolist())
    tickets, messages, events = [], [], []
    msg_id = 0
    for i, row in enumerate(df.itertuples(index=False)):
        cust = cust_of_email[row.email]
        team_agents = agents_by_issue[row.issue_type]
        agent = team_agents[rng.integers(len(team_agents))]
        seed = TicketSeed(product=row.product, subject=row.subject, issue_type=row.issue_type,
                          priority=row.priority, description=row.description,
                          temperament=cust["temperament"], total_returns=cust["total_returns"],
                          kaggle_csat=row.csat)
        # Simulate at a placeholder start, then shift all times into place.
        conv = simulate(seed, agent, team_agents, datetime(2000, 1, 1, tzinfo=timezone.utc), rng, params)
        msgs, evs = conv.messages, conv.events
        status, csat, priority, final_agent = conv.status, conv.csat, conv.priority, conv.agent_id
        escalated, reason, esc_at = conv.status == "escalated", conv.escalation_reason, conv.escalated_at

        # Live ticket: stop right after a customer message, before any escalation trigger.
        cut = None
        if i in live_idx:
            cust_positions = [k for k, m in enumerate(msgs) if m.sender == "customer"]
            trigger = min((e.message_index for e in evs if e.event_type in
                           ("abuse", "manager_request", "priority_raised")), default=len(msgs))
            allowed = [k for k in cust_positions if k < trigger]
            if allowed:
                cut = allowed[rng.integers(len(allowed))]
        if cut is not None:
            msgs = msgs[: cut + 1]
            evs = [e for e in evs if e.message_index <= cut]
            status, csat, escalated, reason, esc_at = "open", None, None, None, None
            priority = row.priority
            final_agent = next((m.agent_id for m in reversed(msgs) if m.agent_id), agent.id)
            end = now - timedelta(minutes=float(rng.uniform(1, 30)))
        else:
            end = now - timedelta(days=float(rng.uniform(0.5, args.days)))
        shift = end - msgs[-1].sent_at

        ticket_id = i + 1
        first_msg_id = msg_id + 1
        for m in msgs:
            msg_id += 1
            messages.append((msg_id, ticket_id, m.sender, m.agent_id, m.text, m.sent_at + shift,
                             m.typing_duration_ms, m.page_open_count, m.sim_frustration))
        for e in evs:
            events.append((ticket_id, first_msg_id + e.message_index, e.event_type,
                           json.dumps(e.details) if e.details else None, e.occurred_at + shift))
        tickets.append((ticket_id, f"kaggle-{row.kaggle_id}", cust["id"], final_agent, row.product,
                        row.purchase_date, row.issue_type, row.subject,
                        msgs[0].text, priority, row.channel,
                        status,
                        csat, escalated, esc_at + shift if esc_at else None, reason,
                        msgs[0].sent_at + shift, None if status == "open" else msgs[-1].sent_at + shift))

    write(args, teams, agents_by_issue, customers, tickets, messages, events)
    report(tickets, messages, events)


def write(args, teams, agents_by_issue, customers, tickets, messages, events) -> None:
    url = get_settings().database_url
    with psycopg.connect(url) as conn:
        conn.execute(SCHEMA.read_text())
        has_data = conn.execute("SELECT EXISTS (SELECT 1 FROM tickets)").fetchone()[0]
        if has_data and not args.replace:
            sys.exit("Database already has tickets. Re-run with --replace to wipe and regenerate.")
        conn.execute("""TRUNCATE teams, agents, customers, tickets, messages, ticket_events,
                        risk_scores, alerts, feedback RESTART IDENTITY CASCADE""")
        agents = {a.id: a for members in agents_by_issue.values() for a in members}
        with conn.cursor() as cur:
            copy(cur, "teams (id, name)", teams)
            copy(cur, "agents (id, name, team_id)", [(a.id, a.name, a.team_id) for a in agents.values()])
            copy(cur, "customers (id, external_id, name, email, age, gender, total_purchases, total_returns, is_synthetic)",
                 [(c["id"], c["external_id"], c["name"], c["email"], c["age"], c["gender"],
                   c["total_purchases"], c["total_returns"], True) for c in customers])
            copy(cur, "tickets (id, external_id, customer_id, agent_id, product, purchase_date, issue_type, "
                      "subject, description, priority, channel, status, csat, escalated, escalated_at, "
                      "escalation_reason, created_at, closed_at)", tickets)
            cur.execute("UPDATE tickets SET is_synthetic = true")
            copy(cur, "messages (id, ticket_id, sender, agent_id, text, sent_at, typing_duration_ms, "
                      "page_open_count, sim_frustration)", messages)
            copy(cur, "ticket_events (ticket_id, message_id, event_type, details, occurred_at)", events)
            # Derived text features that need no model: caps ratio and typing speed.
            cur.execute("""
                UPDATE messages SET
                  caps_ratio = CASE WHEN length(regexp_replace(text, '[^A-Za-z]', '', 'g')) = 0 THEN 0
                      ELSE length(regexp_replace(text, '[^A-Z]', '', 'g'))::real
                         / length(regexp_replace(text, '[^A-Za-z]', '', 'g')) END,
                  typing_speed_cps = CASE WHEN typing_duration_ms > 0
                      THEN length(text) / (typing_duration_ms / 1000.0) END
                WHERE sender = 'customer'""")
            # COPY with explicit ids doesn't move the id counters; bring them up to date.
            for table in ["teams", "agents", "customers", "tickets", "messages"]:
                cur.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                            f"(SELECT coalesce(max(id), 1) FROM {table}))")
    print(f"Wrote to {url.rsplit('/', 1)[-1]}")


def copy(cur, target: str, rows) -> None:
    with cur.copy(f"COPY {target} FROM STDIN") as cp:
        for r in rows:
            cp.write_row(r)


def report(tickets, messages, events) -> None:
    status = Counter(t[11] for t in tickets)
    reasons = Counter(t[15] for t in tickets if t[15])
    closed = [t for t in tickets if t[11] != "open"]
    per_ticket = Counter(m[1] for m in messages if m[2] == "customer")
    print(f"\nTickets: {len(tickets)}   messages: {len(messages)}   events: {len(events)}")
    print("Status:", dict(status))
    print(f"Escalation rate (closed tickets): {status['escalated'] / max(len(closed), 1):.1%}")
    print("Escalation reasons:", dict(reasons))
    print(f"Customer messages per ticket: mean {np.mean(list(per_ticket.values())):.1f}, "
          f"max {max(per_ticket.values())}")
    print("Events:", dict(Counter(e[2] for e in events)))


if __name__ == "__main__":
    main()
