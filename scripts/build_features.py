"""Build the feature table for every customer message and save it as Parquet.

Usage (from the project root, after scripts/score_messages.py):
    uv run python scripts/build_features.py

Output: data/processed/features.parquet, one row per customer message with
  - id columns:      ticket_id, message_id, sent_at, ticket_status
  - the features:    app.features.FEATURES
  - _sim_frustration: the simulator's hidden mood, ONLY for sanity checks.
                     The leading underscore marks it: never train on it.
Labels are added in step 4, from the ticket_events table.
"""
import sys
from collections import defaultdict
from pathlib import Path

import pandas as pd
import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings  # noqa: E402
from app.features import FEATURES, TicketContext, build_features  # noqa: E402

OUT = ROOT / "data" / "processed" / "features.parquet"


def main() -> None:
    with psycopg.connect(get_settings().database_url, row_factory=dict_row) as conn:
        unscored = conn.execute("SELECT count(*) AS n FROM messages WHERE sender='customer' "
                                "AND scored_at IS NULL").fetchone()["n"]
        if unscored:
            sys.exit(f"{unscored} customer messages are unscored. Run scripts/score_messages.py first.")
        # Priority at creation: if it was raised later, the first raise says what it was before.
        tickets = conn.execute("""
            SELECT t.id, t.status, t.issue_type, t.product, c.total_purchases, c.total_returns,
                   coalesce((SELECT e.details->>'from' FROM ticket_events e
                             WHERE e.ticket_id = t.id AND e.event_type = 'priority_raised'
                             ORDER BY e.occurred_at LIMIT 1), t.priority) AS initial_priority
            FROM tickets t JOIN customers c ON c.id = t.customer_id""").fetchall()
        msgs = conn.execute("""
            SELECT id, ticket_id, sender, agent_id, sent_at, sentiment_score, sentiment_label,
                   toxicity_score, abusive_keywords, caps_ratio, typing_speed_cps, page_open_count,
                   sim_frustration
            FROM messages ORDER BY ticket_id, sent_at, id""").fetchall()

    by_ticket = defaultdict(list)
    for m in msgs:
        by_ticket[m["ticket_id"]].append(m)

    out = []
    for t in tickets:
        conv = by_ticket[t["id"]]
        ctx = TicketContext(t["issue_type"], t["product"], t["initial_priority"],
                            t["total_purchases"], t["total_returns"])
        customer_msgs = [m for m in conv if m["sender"] == "customer"]
        for m, feats in zip(customer_msgs, build_features(ctx, conv)):
            out.append({"ticket_id": t["id"], "message_id": m["id"], "sent_at": m["sent_at"],
                        "ticket_status": t["status"], **feats,
                        "_sim_frustration": m["sim_frustration"]})

    df = pd.DataFrame(out)
    for col in ["issue_type", "product"]:
        df[col] = df[col].astype("category")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(OUT, index=False)
    print(f"Wrote {len(df)} rows x {len(FEATURES)} features to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
