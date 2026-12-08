"""Score every past customer message and store it in risk_scores.

Usage (from the project root, after scripts/train_escalation.py):
    uv run python scripts/backfill_risk.py

Gives the dashboard a risk-over-time history for every ticket and sets
tickets.current_risk to each ticket's latest score. Live messages arriving
through the API (step 5) are scored one at a time with the same RiskModel.

Note: most of these tickets were in the training set, so their historical
scores look better than the model really is. data/processed/escalation_report.json
has the honest numbers, measured on the newest 20% of tickets only.
"""
import json
import sys
import time
from pathlib import Path

import pandas as pd
import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings  # noqa: E402
from app.features import FEATURES  # noqa: E402
from app.scoring import get_risk_model  # noqa: E402

FEATURES_PATH = ROOT / "data" / "processed" / "features.parquet"
BATCH = 5000


def main() -> None:
    start = time.time()
    df = pd.read_parquet(FEATURES_PATH)
    model = get_risk_model()
    rows = df[FEATURES].astype(object).where(df[FEATURES].notna(), None).to_dict("records")

    with psycopg.connect(get_settings().database_url) as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE risk_scores, alerts RESTART IDENTITY CASCADE")
        with cur.copy("COPY risk_scores (ticket_id, message_id, score, model_version, features, "
                      "top_reasons, created_at) FROM STDIN") as cp:
            for i in range(0, len(rows), BATCH):
                chunk = rows[i:i + BATCH]
                meta = df.iloc[i:i + BATCH]
                for r, feats, tid, mid, at in zip(model.predict(chunk), chunk, meta.ticket_id,
                                                  meta.message_id, meta.sent_at):
                    cp.write_row((int(tid), int(mid), r["score"], r["model_version"],
                                  json.dumps(feats, default=str), json.dumps(r["top_reasons"]), at))
        cur.execute("""
            UPDATE tickets t SET current_risk = r.score, current_risk_at = r.created_at
            FROM (SELECT DISTINCT ON (ticket_id) ticket_id, score, created_at
                  FROM risk_scores ORDER BY ticket_id, created_at DESC) r
            WHERE t.id = r.ticket_id""")
        print(f"Stored {len(rows)} risk scores, updated {cur.rowcount} tickets "
              f"in {time.time() - start:.0f}s (model {model.version})")


if __name__ == "__main__":
    main()
