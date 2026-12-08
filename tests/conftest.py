"""Shared test setup for the API tests.

- Uses a separate database, complaintesc_test, rebuilt from schema.sql once per
  run and emptied before every test. Your real data is never touched.
- Replaces the 1 GB text models with a tiny fake scorer (fast, predictable).
  The real XGBoost risk model is still used.
"""
import os
import sys
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

TEST_DB = "complaintesc_test"
TEST_URL = f"postgresql://localhost:5432/{TEST_DB}"
SECRET = "test-secret"
os.environ.update(DATABASE_URL=TEST_URL, WEBHOOK_SECRET=SECRET, WARM_MODELS="false")

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()
MODEL = ROOT / "backend" / "models" / "escalation_xgb.json"


class FakeScorer:
    """Stands in for TextScorer: keyword rules instead of neural networks."""
    def score(self, texts):
        from app.nlp.lexicon import find_abusive
        out = []
        for t in texts:
            low = t.lower()
            neg = any(w in low for w in ("ridiculous", "useless", "terrible", "manager", "idiot", "worst"))
            pos = "thank" in low
            label = "negative" if neg else "positive" if pos else "neutral"
            score = -0.9 if neg else 0.8 if pos else 0.0
            out.append({
                "sentiment_label": label, "sentiment_score": score,
                "sentiment_probs": {"negative": 0.9 if neg else 0.05, "neutral": 0.05, "positive": 0.05},
                "toxicity_score": 0.95 if "idiot" in low else 0.01,
                "abusive_keywords": find_abusive(t),
                "sentiment_model_version": "fake-sentiment", "toxicity_model_version": "fake-toxicity",
            })
        return out


@pytest.fixture(scope="session")
def test_db():
    with psycopg.connect("postgresql://localhost:5432/postgres", autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(TEST_DB)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TEST_DB)))
    with psycopg.connect(TEST_URL) as conn:
        conn.execute((ROOT / "backend" / "db" / "schema.sql").read_text())
    return TEST_URL


@pytest.fixture
def client(test_db):
    if not MODEL.exists():
        pytest.skip("train the model first (scripts/train_escalation.py)")
    with psycopg.connect(test_db) as conn:
        conn.execute("""TRUNCATE teams, agents, customers, tickets, messages, ticket_events,
                        risk_scores, alerts, feedback RESTART IDENTITY CASCADE""")
        conn.execute("UPDATE app_settings SET value = '70' WHERE key = 'alert_threshold'")

    from fastapi.testclient import TestClient

    from app import pipeline
    from app.main import app
    pipeline.text_scorer_factory = FakeScorer
    with TestClient(app) as c:
        c.headers.update({"X-Webhook-Secret": SECRET})
        yield c


@pytest.fixture
def db(test_db):
    from psycopg.rows import dict_row
    with psycopg.connect(test_db, row_factory=dict_row, autocommit=True) as conn:
        yield conn
