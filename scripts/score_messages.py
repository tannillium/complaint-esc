"""Run sentiment + toxicity + lexicon over every unscored customer message.

Usage (from the project root):
    uv run python scripts/score_messages.py            # only messages not yet scored
    uv run python scripts/score_messages.py --rescore  # everything (e.g. after a model change)

Results are written back in bulk: COPY into a temporary table, then one
UPDATE ... FROM join, which is far faster than 100k single-row UPDATEs.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings  # noqa: E402
from app.nlp.models import get_scorer  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rescore", action="store_true")
    ap.add_argument("--batch", type=int, default=64)
    args = ap.parse_args()

    with psycopg.connect(get_settings().database_url) as conn:
        where = "sender = 'customer'" + ("" if args.rescore else " AND scored_at IS NULL")
        rows = conn.execute(f"SELECT id, text FROM messages WHERE {where} ORDER BY id").fetchall()
        print(f"{len(rows)} customer messages to score")
        if not rows:
            return
        scorer = get_scorer()
        # Sort by length so each batch has similar-length texts (less padding = faster).
        rows.sort(key=lambda r: len(r[1]))

        results, start = [], time.time()
        for i in range(0, len(rows), args.batch):
            batch = rows[i:i + args.batch]
            for (mid, _), r in zip(batch, scorer.score([t for _, t in batch])):
                results.append((mid, r["sentiment_label"], r["sentiment_score"],
                                json.dumps(r["sentiment_probs"]), r["toxicity_score"],
                                r["abusive_keywords"], r["sentiment_model_version"],
                                r["toxicity_model_version"]))
            done = i + len(batch)
            if done % (args.batch * 100) < args.batch or done == len(rows):
                rate = done / (time.time() - start)
                print(f"  {done}/{len(rows)}  ({rate:.0f} msg/s, ~{(len(rows) - done) / rate / 60:.1f} min left)")

        with conn.cursor() as cur:
            cur.execute("""CREATE TEMP TABLE scores (id BIGINT, label TEXT, score REAL, probs JSONB,
                           tox REAL, kw TEXT[], sv TEXT, tv TEXT) ON COMMIT DROP""")
            with cur.copy("COPY scores FROM STDIN") as cp:
                for r in results:
                    cp.write_row(r)
            cur.execute("""UPDATE messages m SET sentiment_label = s.label, sentiment_score = s.score,
                             sentiment_probs = s.probs, toxicity_score = s.tox, abusive_keywords = s.kw,
                             sentiment_model_version = s.sv, toxicity_model_version = s.tv,
                             scored_at = now()
                           FROM scores s WHERE m.id = s.id""")
            print(f"Updated {cur.rowcount} messages in {(time.time() - start) / 60:.1f} min")


if __name__ == "__main__":
    main()
