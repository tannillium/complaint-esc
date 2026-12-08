# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

React + Vite (plain CSS, JavaScript) in `frontend/`, talking to the FastAPI backend on port 8000 (REST + WebSocket `/ws`). Chosen by the user; Streamlit was rejected.

## Users

A customer-support supervisor or team lead at a desk. The dashboard stays open next to their other tools for the whole shift. They react to alerts as they arrive, decide which conversation to step into first, and review how agents and teams are doing.

Right now the product is a portfolio and demo piece: reviewers and employers see it running on synthetic data. It should behave as if a real supervisor relied on it, but it is not deployed to a real support team.

## Product Purpose

ComplaintEsc plugs into a company's existing support chatbot; it is not a chatbot. It scores customer sentiment in real time, predicts which open conversations will escalate, alerts supervisors before that happens, and ranks live conversations by risk. It also shows sentiment trends by agent and team.

Success: the supervisor sees which conversation needs them now and why, in seconds, and can trust and correct the model.

## Positioning

The risk is a calibrated escalation probability (0–100, where "70" means about a 70% chance), not a raw sentiment score. Every score comes with SHAP reasons in plain English, given as points that add up exactly to the score minus the model's average risk. Supervisors mark predictions correct or wrong, and those labels feed fine-tuning.

## Operating Context

- The backend receives chatbot webhooks (ticket created, message received, ticket closed), scores each customer message, and pushes events over a WebSocket: `message`, `risk_updated`, `alert_created`, `alert_updated`, `ticket_created`, `ticket_updated`, `settings`.
- Alerts fire when risk crosses the alert threshold (default 70; the user decided to keep it). Alerts can be acknowledged and resolved.
- Org structure: 4 teams of 6 agents each. Tickets carry issue type, product, priority, assigned agent and team.

## Capabilities and Constraints

- v1 screens: a live table ranked by risk, conversation detail (risk-over-time chart, messages with sentiment and toxicity, SHAP reasons, alerts, correct/wrong feedback), trends by agent and team (sentiment over time, escalation rate, CSAT), an alert list with acknowledge/resolve, and a threshold control.
- Not in v1: login, Slack/email alerts, Zendesk/Intercom connectors, Docker, a queue.
- Model facts to show honestly: at threshold 70, about 67% of escalations are caught, only 15% before the triggering message, and 2% of calm tickets get false alarms (`data/processed/escalation_report.json`).
- Known weaknesses: the sentiment model sometimes labels angry CAPITALS text "positive". In the synthetic data, low priority pushes risk up.
- Terminology: ticket = conversation; risk = escalation probability; alert; threshold; reasons (SHAP points).

## Evidence on Hand

- About 8,469 synthetic tickets and 101k messages over 90 days, built on the Kaggle `suraj520/customer-support-ticket-dataset`. 120 open live tickets.
- All training data is synthetic, and the UI and README must say so. There are no real customers, testimonials or production results, so never fabricate any.

## Product Principles

1. Triage first: the most urgent conversation and the reason it is urgent must be readable at a glance.
2. Show the why: every risk number comes with its reasons; no unexplained scores.
3. Be honest about the model: show calibration, known weak spots and synthetic-data caveats instead of hiding them.
4. Human in the loop: supervisors can correct the model wherever it makes a judgment.
5. Calm under live updates: new data arrives without making the screen jump or lose the supervisor's place.

## Accessibility & Inclusion

- WCAG 2.2 AA, including full keyboard operation.
- Colour-blind safe: risk, sentiment and trend encodings must work for red-green colour blindness. Never rely on colour alone; back it up with numbers, text or shape.
- Screen readers: new alerts are announced through a polite live region, and tables and charts have text alternatives.
- Reduced motion: respect `prefers-reduced-motion`. Live updates must not flash or animate position for those users.
