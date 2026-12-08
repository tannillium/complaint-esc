"""End-to-end API tests: webhooks in, scores/alerts/WebSocket events out.

In FastAPI's TestClient, background tasks finish before the request call
returns, so after posting a message its score is already in the database.
"""
from datetime import datetime, timedelta, timezone

import pytest

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
AGENT = {"id": "ag-1", "name": "Pat K.", "team": "Billing & Payments"}


def new_ticket(client, tid="T-1", priority="medium"):
    r = client.post("/webhooks/ticket-created", json={
        "ticket_id": tid, "agent": AGENT, "product": "iPhone", "issue_type": "Refund request",
        "subject": "Refund request", "priority": priority, "created_at": T0.isoformat(),
        "customer": {"id": "cust-1", "name": "Sam Lee", "total_purchases": 5, "total_returns": 3}})
    assert r.status_code == 200, r.text
    return r.json()["ticket_id"]


def say(client, text, n, sender="customer", tid="T-1", **extra):
    body = {"ticket_id": tid, "message_id": f"{tid}-m{n}", "sender": sender, "text": text,
            "sent_at": (T0 + timedelta(minutes=n)).isoformat(), **extra}
    if sender == "customer":
        body.setdefault("typing_duration_ms", 4000)
        body.setdefault("page_open_count", n)
    else:
        body["agent"] = AGENT
    return client.post("/webhooks/message-received", json=body)


ANGRY = [
    "This is ridiculous, still broken.",
    "Your support is TERRIBLE and USELESS!!",
    "You people are useless idiots. I WANT A MANAGER NOW!!!",
]


def test_webhooks_need_the_secret(client):
    r = client.post("/webhooks/ticket-created", json={}, headers={"X-Webhook-Secret": "wrong"})
    assert r.status_code == 401


def test_bad_payload_is_rejected_with_details(client):
    r = client.post("/webhooks/ticket-created", json={"ticket_id": "T-9", "priority": "urgent",
                                                       "customer": {"id": "c"}})
    assert r.status_code == 422
    assert "priority" in r.text


def test_message_for_unknown_ticket_is_404(client):
    assert say(client, "hello", 1, tid="nope").status_code == 404


def test_customer_message_is_scored(client, db):
    tid = new_ticket(client)
    r = say(client, "Hi, my refund hasn't arrived.", 1)
    assert r.status_code == 202 and r.json()["scoring"] is True

    msg = db.execute("SELECT * FROM messages WHERE ticket_id = %s", (tid,)).fetchone()
    assert msg["sentiment_label"] == "neutral" and msg["scored_at"] is not None
    assert msg["typing_speed_cps"] > 0 and msg["caps_ratio"] < 0.2
    risk = db.execute("SELECT * FROM risk_scores WHERE ticket_id = %s", (tid,)).fetchall()
    assert len(risk) == 1 and 0 <= float(risk[0]["score"]) <= 100
    ticket = db.execute("SELECT current_risk FROM tickets WHERE id = %s", (tid,)).fetchone()
    assert ticket["current_risk"] == risk[0]["score"]


def test_agent_messages_are_stored_but_not_scored(client, db):
    new_ticket(client)
    r = say(client, "Let me check that for you.", 1, sender="agent")
    assert r.json()["scoring"] is False
    assert db.execute("SELECT count(*) AS n FROM risk_scores").fetchone()["n"] == 0


def test_retried_webhook_is_not_scored_twice(client, db):
    new_ticket(client)
    assert say(client, "Hello?", 1).json()["duplicate"] is False
    assert say(client, "Hello?", 1).json()["duplicate"] is True
    assert db.execute("SELECT count(*) AS n FROM risk_scores").fetchone()["n"] == 1


def test_risk_rises_as_the_customer_gets_angry(client, db):
    tid = new_ticket(client)
    say(client, "Hi, quick question about my refund.", 1)
    for i, text in enumerate(ANGRY, start=2):
        say(client, "Please try restarting it.", i * 10, sender="agent")
        say(client, text, i * 10 + 5)
    scores = [float(r["score"]) for r in db.execute(
        "SELECT score FROM risk_scores WHERE ticket_id = %s ORDER BY created_at", (tid,))]
    assert len(scores) == 4
    assert scores[-1] > scores[0]

    detail = client.get(f"/api/tickets/{tid}").json()
    assert len(detail["risk_history"]) == 4 and len(detail["messages"]) == 7
    row = next(t for t in client.get("/api/tickets").json()["tickets"] if t["id"] == tid)
    assert row["recent_scores"] == [h["score"] for h in detail["risk_history"]]
    assert detail["latest_reasons"], "expected SHAP reasons for the latest score"


def test_alert_fires_once_then_closes_with_the_ticket(client, db):
    tid = new_ticket(client)
    client.put("/api/settings/alert-threshold", json={"value": 0})   # every score crosses 0
    say(client, "Where is my refund?", 1)
    say(client, "This is ridiculous.", 2)
    alerts = client.get("/api/alerts").json()
    assert len(alerts) == 1, "a second high score must not create a second open alert"

    acked = client.post(f"/api/alerts/{alerts[0]['id']}/acknowledge").json()
    assert acked["status"] == "acknowledged"

    assert any(t["id"] == tid for t in client.get("/api/tickets").json()["tickets"])
    r = client.post("/webhooks/ticket-closed", json={"ticket_id": "T-1", "status": "resolved", "csat": 2})
    assert r.json()["alerts_resolved"] == 1
    assert not any(t["id"] == tid for t in client.get("/api/tickets").json()["tickets"])


def test_threshold_setting_round_trip(client):
    assert client.get("/api/settings").json()["alert_threshold"] == 70
    assert client.put("/api/settings/alert-threshold", json={"value": 55}).status_code == 200
    assert client.get("/api/settings").json()["alert_threshold"] == 55
    assert client.put("/api/settings/alert-threshold", json={"value": 150}).status_code == 422


def test_websocket_receives_live_events(client):
    new_ticket(client)
    with client.websocket_connect("/ws") as ws:
        say(client, "This is ridiculous!!", 1)
        events = [ws.receive_json(), ws.receive_json()]
    assert [e["type"] for e in events] == ["message", "risk_updated"]
    assert 0 <= events[1]["score"] <= 100


def test_feedback_records_the_model_version(client, db):
    tid = new_ticket(client)
    say(client, "Thanks, that worked!", 1)
    mid = db.execute("SELECT id FROM messages WHERE ticket_id = %s", (tid,)).fetchone()["id"]
    r = client.post("/api/feedback", json={"target_type": "message_sentiment", "message_id": mid,
                                           "verdict": "wrong", "corrected_label": "neutral"})
    assert r.status_code == 201 and r.json()["model_version"] == "fake-sentiment"
    assert client.post("/api/feedback", json={"target_type": "alert", "verdict": "correct"}).status_code == 422


def test_trends_groups_by_team_and_agent(client):
    new_ticket(client)
    say(client, "This is terrible.", 1)
    for group in ("team", "agent"):
        body = client.get("/api/trends", params={"group": group, "days": 365}).json()
        assert body["series"] and body["series"][0]["points"][0]["avg_sentiment"] < 0


def test_features_never_see_an_unscored_earlier_message(client, db):
    """Race guard: message 1 is stored but not scored yet (e.g. its task is slow or
    failed) when message 2 is scored. Message 2 must score message 1 first."""
    tid = new_ticket(client)
    db.execute("""INSERT INTO messages (external_id, ticket_id, sender, text, sent_at, page_open_count)
                  VALUES ('T-1-m1', %s, 'customer', 'This is ridiculous.', %s, 1)""", (tid, T0))
    say(client, "Thanks, that worked!", 2)
    m1 = db.execute("SELECT sentiment_score, scored_at FROM messages WHERE external_id='T-1-m1'").fetchone()
    assert m1["scored_at"] is not None, "earlier message was not caught up"
    feats = db.execute("SELECT features FROM risk_scores WHERE ticket_id = %s", (tid,)).fetchone()["features"]
    assert feats["msg_no"] == 2
    assert feats["sentiment_min"] == pytest.approx(-0.9), "message 1's negative sentiment was missed"


def test_model_report_lists_threshold_tradeoffs(client):
    r = client.get("/api/model-report")
    if r.status_code == 404:      # no trained model on this machine
        return
    assert "70" in r.json()["thresholds"]
