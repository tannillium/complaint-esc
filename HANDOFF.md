# Handoff: ComplaintEsc, ready for step 6 (React dashboard)

## Goal
A system that plugs into a company's EXISTING support chatbot (we don't build a chatbot). It scores customer sentiment in real time, predicts which conversations will escalate, alerts supervisors, and shows a dashboard ranked by risk, with trends by agent and team.

Working directory: `/Users/tanishqjain/Documents/COMPLAINTesc`. The user is an intermediate developer: explain what each step builds and why.

## Status
Steps 1–5 of 7 are done and tested (22 tests pass: `uv run pytest tests -q`). **Next: step 6, the React dashboard.** Then step 7: alerts and the simulator demo.

| Step | Status |
|---|---|
| 1. Environment + DB schema | done |
| 2. Synthetic data generator | done |
| 3. Sentiment, toxicity and feature pipeline | done |
| 4. XGBoost model + SHAP + risk backfill | done |
| 5. FastAPI webhooks + WebSocket + dashboard API | done |
| 6. React dashboard | **next** |
| 7. Alerts and simulator demo | to do |

Interrupted, nothing written: `/create-verification-skill` was started for the API, then stopped while still reading its reference files. Redo it later if wanted. It's simpler to do once the dashboard exists, because it can then cover the UI as well.

## Step 6 rules (from CLAUDE.md and the user)
- **Use the `impeccable` skill on all frontend work, automatically, without being asked:**
  1. `init` writes PRODUCT.md if it's missing.
  2. `shape` / new-work plans each screen. The dashboard is **Operate** mode.
  3. After building a screen, run `critique` and fix what it finds.
  4. Before calling a screen done, run `polish`, then `audit`.

  Tell the user what each pass found.
- The impeccable design-detector hook is **on** for this project (`.impeccable/config.json`). It reports issues after edits to UI files.
- Stack: **React + Vite**, HTML/CSS/JS, not Streamlit. Node 26 on an Apple M3. Put it in `frontend/`, which is empty now. Vite's dev port 5173 is already allowed by the API's CORS.
- Add a `frontend` entry to `.claude/launch.json` next to the existing `api` one.

## Dashboard scope (v1: three screens)
1. **Live table:** customers ranked by risk, showing sentiment, issue type, product, priority, assigned agent and team, key features, top reason, and an open-alert flag.
2. **Conversation detail:** a risk-over-time chart, the messages with their sentiment and toxicity, the top SHAP reasons in points, alerts, and correct/wrong feedback buttons.
3. **Trends:** customer sentiment over time by agent and by team, with escalation rate and CSAT summaries.

Also needed: an alert list with acknowledge/resolve, and a threshold control.

Not in v1: login, Slack/email alerts, Zendesk/Intercom connectors, Docker, a queue.

## API the dashboard uses (FastAPI, port 8000)
Start it:
```bash
uv run uvicorn app.main:app --app-dir backend --port 8000
```
Alternatively, use the preview config named `api`. It takes about 15 s to start while the text models load. Docs are at http://localhost:8000/docs.

- `GET /api/tickets?limit&min_risk` returns `{threshold, tickets:[{id, external_id, risk, risk_at, issue_type, product, priority, status, customer_name, agent_name, team_name, sentiment_label, sentiment_score, last_message_at, top_reasons, key_features:{msg_no, sentiment_min, sentiment_slope, toxicity_max, caps_max, page_opens_now, last_agent_delay_s, agent_changes, return_rate}, open_alert_id}]}`.
  - Only open tickets (`closed_at IS NULL`) are returned, highest risk first.
- `GET /api/tickets/{id}` returns `{ticket, messages[], risk_history[{id, message_id, score, created_at}], latest_reasons[], alerts[], events[], threshold}`.
- `GET /api/trends?group=team|agent&bucket=day|week&days=1..365` returns `{series:[{group_id, group_name, points:[{period, avg_sentiment, messages, negative_share}]}], summary:[{group_id, group_name, tickets, escalation_rate, avg_csat}]}`.
- `GET /api/alerts?status=open|acknowledged|resolved|all`
- `POST /api/alerts/{id}/acknowledge`
- `POST /api/alerts/{id}/resolve`
- `GET /api/settings`
- `PUT /api/settings/alert-threshold {value: 0-100}`
- `POST /api/feedback {target_type: message_sentiment|alert, message_id|alert_id, verdict: correct|wrong, corrected_label?}`
- `GET /api/health`
- WebSocket `/ws` pushes JSON events: `message`, `risk_updated` (ticket_id, message_id, score, top_reasons, sentiment fields), `alert_created`, `alert_updated`, `ticket_created`, `ticket_updated`, `settings`.
- Webhooks for the chatbot, which need the `X-Webhook-Secret` header (in `.env`): `POST /webhooks/ticket-created`, `/webhooks/message-received` (returns 202, scored in the background, repeats are skipped), `/webhooks/ticket-closed`.
- Each SHAP reason is `{feature, label (plain English), value, impact (log-odds), points}`. The points of all features add up exactly to the score minus the model's average risk.

## Data currently in Postgres (`complaintesc`, local Postgres 16)
- 8,469 synthetic tickets on top of the Kaggle `suraj520/customer-support-ticket-dataset`, about 101k messages, spread over the last 90 days.
- 16.4% of finished tickets escalated.
- 4 teams with 6 agents each. Escalation rates range from Retention 28% down to Product Advice 4%.
- **120 open "live" tickets**, cut off mid-conversation. Their risk peaks around 53, so **no live ticket is above 70 and there are no open alerts yet.** Step 7's simulator will create those. For the dashboard, a few webhook calls with angry messages will create alerts, but delete such test tickets afterwards.
- Every customer message has a risk score in `risk_scores`, so history charts work. Most of these tickets were in the training data, so their past scores look better than the model really is.

## Model facts worth showing in the UI
- Risk is a calibrated 0–100 score: "70" really means about a 70% chance.
- Alert threshold: **70. The user decided to keep it**, so don't suggest lowering it again. At 70, about 67% of escalations are caught but only 15% *before* the triggering message, and 2% of calm tickets get false alarms. These numbers are in `data/processed/escalation_report.json`.
- Known weakness: the sentiment model sometimes calls angry CAPITALS text "positive". The feedback buttons collect corrections for fine-tuning.
- Simulator quirk: low priority pushes risk up, because only non-critical tickets can have their priority raised. This is an artifact of the synthetic data.
- All training data is synthetic, so the model learns the simulator's rules. The README states this caveat.

## Layout
- `backend/app/`
  - `main.py`, `config.py`, `db.py` (async pool)
  - `schemas.py`, `realtime.py` (WebSocket hub)
  - `pipeline.py` (live scoring, with a per-ticket lock and catch-up scoring)
  - `features.py` (one shared feature builder), `labels.py`, `scoring.py` (RiskModel + SHAP points)
  - `nlp/` (models, lexicon, text_stats)
  - `routers/` (webhooks, dashboard)
- `backend/db/schema.sql`: idempotent schema.
- `backend/models/`: the trained model (git-ignored).
- `config/models.yaml`: model names and versions, label settings, `exclude_features: [product]`, alert threshold.
- `simulator/engine.py` and `text.py`: the conversation engine. Reuse it for step 7's demo.
- `scripts/`:
  - `setup_db.py`, `generate_synthetic.py`
  - `score_messages.py`, `build_features.py`
  - `train_escalation.py`, `backfill_risk.py`
- `tests/`: 22 tests. The API tests use a separate `complaintesc_test` DB and a fake text scorer.
- `README.md`: full setup and commands. `CLAUDE.md`: working rules.

## Gotchas already solved (don't re-break)
- **macOS OpenMP clash:** importing torch before xgboost segfaults. `backend/app/__init__.py` imports xgboost first, so keep it.
- **Hugging Face loading:** models load from the local cache first (`local_files_only`). Online checks used to hang startup.
- **`brew install libomp`** is needed for XGBoost on a Mac (already installed).
- **Python:** 3.12 via `uv`, with the venv in `.venv`. Run everything with `uv run` from the project root.
