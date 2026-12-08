-- ComplaintEsc database schema (PostgreSQL 16).
-- Safe to run more than once: every object uses IF NOT EXISTS.
--
-- Shape of the data:
--   teams 1-* agents 1-* tickets *-1 customers
--   tickets 1-* messages, 1-* risk_scores, 1-* alerts
--   feedback  -> supervisor "correct/wrong" labels for later fine-tuning
--   app_settings -> runtime knobs such as the alert threshold

-- ---------------------------------------------------------------- people
CREATE TABLE IF NOT EXISTS teams (
    id          SERIAL PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agents (
    id          SERIAL PRIMARY KEY,
    name        TEXT NOT NULL,
    team_id     INTEGER REFERENCES teams(id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per customer. external_id is the id in the company's own system,
-- so repeated ticket_created webhooks for the same person update one row.
CREATE TABLE IF NOT EXISTS customers (
    id               SERIAL PRIMARY KEY,
    external_id      TEXT NOT NULL UNIQUE,
    name             TEXT,
    email            TEXT,
    age              SMALLINT,
    gender           TEXT,
    total_purchases  INTEGER NOT NULL DEFAULT 0,   -- customer-history features
    total_returns    INTEGER NOT NULL DEFAULT 0,
    is_synthetic     BOOLEAN NOT NULL DEFAULT false,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- tickets
CREATE TABLE IF NOT EXISTS tickets (
    id              SERIAL PRIMARY KEY,
    external_id     TEXT NOT NULL UNIQUE,
    customer_id     INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    agent_id        INTEGER REFERENCES agents(id) ON DELETE SET NULL,  -- current agent
    product         TEXT,
    purchase_date   DATE,
    issue_type      TEXT,          -- Kaggle "Ticket Type": refund, billing, technical...
    subject         TEXT,
    description     TEXT,
    priority        TEXT CHECK (priority IN ('low','medium','high','critical')),
    channel         TEXT,          -- chat, email, phone, social media
    status          TEXT NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open','escalated','resolved','closed')),
    csat            SMALLINT,      -- 1-5, only known after closing

    -- Latest risk, copied here so the live table can sort without a join.
    -- The full history lives in risk_scores.
    current_risk    NUMERIC(5,2),
    current_risk_at TIMESTAMPTZ,

    -- Training label (synthetic data only, or real outcome later).
    escalated       BOOLEAN,
    escalated_at    TIMESTAMPTZ,
    escalation_reason TEXT CHECK (escalation_reason IN
                      ('manager_request','priority_raised','abuse_with_frustration')),

    is_synthetic    BOOLEAN NOT NULL DEFAULT false,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at       TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS tickets_risk_idx   ON tickets (current_risk DESC NULLS LAST)
    WHERE status IN ('open','escalated');
CREATE INDEX IF NOT EXISTS tickets_agent_idx  ON tickets (agent_id);
CREATE INDEX IF NOT EXISTS tickets_customer_idx ON tickets (customer_id);

-- ---------------------------------------------------------------- messages
-- One row per chat message, from the customer or an agent. Raw signals
-- come from the webhook; the NLP columns are filled in by the scorer.
CREATE TABLE IF NOT EXISTS messages (
    id                 BIGSERIAL PRIMARY KEY,
    ticket_id          INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    sender             TEXT NOT NULL CHECK (sender IN ('customer','agent','bot')),
    agent_id           INTEGER REFERENCES agents(id) ON DELETE SET NULL,  -- who replied (agent changes)
    text               TEXT NOT NULL,
    sent_at            TIMESTAMPTZ NOT NULL,

    -- Browser signals from the JS snippet (customer messages only)
    typing_duration_ms INTEGER,
    page_open_count    INTEGER,

    -- Derived text features
    caps_ratio         REAL,        -- share of letters in CAPITALS, 0-1
    typing_speed_cps   REAL,        -- characters per second

    -- Model outputs
    sentiment_label    TEXT CHECK (sentiment_label IN ('negative','neutral','positive')),
    sentiment_score    REAL,        -- P(positive) - P(negative), from -1 to 1
    sentiment_probs    JSONB,       -- {"negative":0.8,"neutral":0.15,"positive":0.05}
    toxicity_score     REAL,        -- 0-1
    abusive_keywords   TEXT[] NOT NULL DEFAULT '{}',  -- lexicon hits, e.g. {"speak to a manager"}
    sentiment_model_version TEXT,
    toxicity_model_version  TEXT,
    scored_at          TIMESTAMPTZ,

    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_ticket_time_idx ON messages (ticket_id, sent_at);
-- For the trends screen (sentiment over time by agent/team)
CREATE INDEX IF NOT EXISTS messages_time_idx ON messages (sent_at) WHERE sender = 'customer';

-- Hidden frustration level from the simulator (0-1). Synthetic data only:
-- used to check the generator, NEVER as a model feature (it would leak the answer).
ALTER TABLE messages ADD COLUMN IF NOT EXISTS sim_frustration REAL;

-- ---------------------------------------------------------------- events
-- Things that happen during a conversation, tied to the message they came with.
-- The escalation label ("does an escalation event occur within the next N
-- customer messages?") is computed from this table in step 4.
CREATE TABLE IF NOT EXISTS ticket_events (
    id          BIGSERIAL PRIMARY KEY,
    ticket_id   INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    message_id  BIGINT REFERENCES messages(id) ON DELETE SET NULL,
    event_type  TEXT NOT NULL CHECK (event_type IN
                ('manager_request','priority_raised','abuse','agent_change','resolved','escalated')),
    details     JSONB,          -- e.g. {"from":"medium","to":"high"}
    occurred_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS ticket_events_ticket_idx ON ticket_events (ticket_id, occurred_at);

-- ---------------------------------------------------------------- risk
-- A new row after every customer message, so we can draw risk over time.
CREATE TABLE IF NOT EXISTS risk_scores (
    id             BIGSERIAL PRIMARY KEY,
    ticket_id      INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    message_id     BIGINT REFERENCES messages(id) ON DELETE SET NULL,  -- message that triggered it
    score          NUMERIC(5,2) NOT NULL CHECK (score BETWEEN 0 AND 100),
    model_version  TEXT NOT NULL,
    features       JSONB NOT NULL,   -- exact feature values the model saw
    top_reasons    JSONB,            -- SHAP: [{"feature":"min_sentiment","value":-0.9,"impact":12.4}, ...]
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS risk_ticket_time_idx ON risk_scores (ticket_id, created_at);

-- ---------------------------------------------------------------- alerts
CREATE TABLE IF NOT EXISTS alerts (
    id               BIGSERIAL PRIMARY KEY,
    ticket_id        INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    risk_score_id    BIGINT REFERENCES risk_scores(id) ON DELETE SET NULL,
    score            NUMERIC(5,2) NOT NULL,
    threshold        NUMERIC(5,2) NOT NULL,   -- threshold in force when it fired
    status           TEXT NOT NULL DEFAULT 'open'
                     CHECK (status IN ('open','acknowledged','resolved')),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    acknowledged_at  TIMESTAMPTZ,
    resolved_at      TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS alerts_status_idx ON alerts (status, created_at DESC);
-- At most one open alert per ticket, so re-scoring doesn't spam supervisors.
CREATE UNIQUE INDEX IF NOT EXISTS alerts_one_open_per_ticket
    ON alerts (ticket_id) WHERE status = 'open';

-- ---------------------------------------------------------------- feedback
-- Supervisors mark a message's sentiment or an alert as correct/wrong.
-- These rows become labelled data for fine-tuning later.
CREATE TABLE IF NOT EXISTS feedback (
    id               BIGSERIAL PRIMARY KEY,
    target_type      TEXT NOT NULL CHECK (target_type IN ('message_sentiment','alert')),
    message_id       BIGINT REFERENCES messages(id) ON DELETE CASCADE,
    alert_id         BIGINT REFERENCES alerts(id) ON DELETE CASCADE,
    verdict          TEXT NOT NULL CHECK (verdict IN ('correct','wrong')),
    corrected_label  TEXT,            -- e.g. 'neutral' when sentiment was wrong
    model_version    TEXT,            -- version that made the judged prediction
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((target_type = 'message_sentiment' AND message_id IS NOT NULL)
        OR (target_type = 'alert' AND alert_id IS NOT NULL))
);

-- ---------------------------------------------------------------- settings
CREATE TABLE IF NOT EXISTS app_settings (
    key         TEXT PRIMARY KEY,
    value       JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO app_settings (key, value) VALUES ('alert_threshold', '70')
ON CONFLICT (key) DO NOTHING;

-- ---------------------------------------------------------------- webhook ids (step 5)
-- IDs from the company's own chatbot. messages.external_id makes webhooks
-- idempotent: a retried delivery of the same message is recognised and skipped.
ALTER TABLE agents   ADD COLUMN IF NOT EXISTS external_id TEXT;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS external_id TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS agents_external_id_idx   ON agents (external_id);
CREATE UNIQUE INDEX IF NOT EXISTS messages_external_id_idx ON messages (external_id);
-- Synthetic agents get a predictable id so the simulator can refer to them.
UPDATE agents SET external_id = 'agent-' || id WHERE external_id IS NULL;
