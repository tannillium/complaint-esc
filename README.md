# ComplaintEsc

ComplaintEsc plugs into a company's existing support chatbot. It scores the
sentiment of each customer message as it arrives, predicts which conversations
will escalate and alerts a supervisor before they do.

## Layout
- `backend/` holds the FastAPI app, the ML code and the database schema, `backend/db/schema.sql`.
- `frontend/` holds the React and Vite dashboard.
- `simulator/` is a fake company chatbot that sends webhooks for demos.
- `scripts/` holds setup and data generation.
- `config/models.yaml` names each model and its version. Change models there.
- `data/raw/` takes the Kaggle CSV. Git ignores it.

## Setup
You need `uv` and a local Postgres 16. Start Postgres with `brew services start postgresql@16`.

```bash
cp .env.example .env
uv sync                                # installs Python 3.12 dependencies into .venv
uv run python scripts/setup_db.py      # creates the "complaintesc" database and its tables

# Kaggle dataset. It is public, so no login is needed.
curl -L -o /tmp/tickets.zip https://www.kaggle.com/api/v1/datasets/download/suraj520/customer-support-ticket-dataset
unzip -o /tmp/tickets.zip -d data/raw

# Synthetic conversations, events and labels. Takes about 1 minute.
# The same --seed always gives the same data.
uv run python scripts/generate_synthetic.py --replace

# Sentiment, toxicity and keyword hits for every customer message.
# Takes about 11 minutes on an M3. The first run also downloads about 1 GB of models from Hugging Face.
uv run python scripts/score_messages.py

# One feature row per customer message, written to data/processed/features.parquet
uv run python scripts/build_features.py

# XGBoost escalation model. On macOS it needs OpenMP: brew install libomp
uv run python scripts/train_escalation.py   # about 10 seconds, prints the test-set report
uv run python scripts/backfill_risk.py      # risk history for every past message

uv run pytest tests -q        # uses a separate complaintesc_test database
```

## Run the API
```bash
uv run uvicorn app.main:app --app-dir backend --port 8000
```
The API takes about 15 seconds to start while the text models load. Its
interactive docs are at http://localhost:8000/docs.

## Run the dashboard
```bash
npm install --prefix frontend
npm run dev --prefix frontend
```
Open http://localhost:5173. Vite forwards `/api` and `/ws` to the API on port 8000.
To use an API on another port, set `API_URL`, for example `API_URL=http://localhost:8001`.

## Check it works with a fake chatbot
With the API and the dashboard running, send a few random conversations:
```bash
uv run python scripts/demo_chatbot.py                # API on port 8000
uv run python scripts/demo_chatbot.py --angry 3      # more furious customers, more alerts
```
The script invents each conversation with the simulator and sends it through the
real webhooks, one message every 1.5 seconds. Two customers start furious by default,
so the run usually raises an alert. Resolved conversations are closed at the end.
Escalated ones stay open. It prints each conversation's latest and peak risk when it
finishes. Use `--api` for another address and `--seed` to replay the same run.

### Webhooks from the company's chatbot
Every call needs the header `X-Webhook-Secret` set to `WEBHOOK_SECRET` from `.env`.
Each webhook is safe to retry.

| Endpoint | When the chatbot sends it | What ComplaintEsc does |
|---|---|---|
| `POST /webhooks/ticket-created` | A conversation opens. | Stores the customer profile, product, issue type, priority and agent. |
| `POST /webhooks/message-received` | Any message is sent. | Returns 202 at once and scores customer messages in the background. Each `message_id` must be unique. A repeated id is skipped. |
| `POST /webhooks/ticket-closed` | A conversation ends. | Removes the conversation from the live table and resolves its open alert. |

### Live updates
Connect a WebSocket to `/ws` to receive `message`, `risk_updated`, `alert_created`,
`alert_updated`, `ticket_created`, `ticket_updated` and `settings` events as JSON.

### Known limits of version 1
- The dashboard API has no login. Run it on a trusted network only.
- The server keeps its list of WebSocket clients in memory. Run a single server process.

The simulation rules are in `simulator/engine.py`, which models customer frustration,
and `simulator/text.py`, which holds the message templates. The column
`messages.sim_frustration` is the simulator's hidden state. Use it to check the
data. Never use it as a model feature.

## Data caveat
The base dataset is Kaggle `suraj520/customer-support-ticket-dataset`, with one row
per ticket. The generator invents everything else from a hidden frustration level per
customer: multi-turn conversations, timestamps, typing speed, capitals, page opens,
purchase and return counts, agents, teams and escalation labels. The escalation model
therefore learns the simulator's patterns, not real customer behaviour. Retrain it on
real data before anyone relies on it.
