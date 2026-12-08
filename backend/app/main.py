"""FastAPI application.

Run (from the project root):
    uv run uvicorn app.main:app --app-dir backend --reload --port 8000
Then open http://localhost:8000/docs for interactive API docs.
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app import pipeline
from app.config import get_settings
from app.db import close_pool, open_pool, pool
from app.realtime import hub
from app.routers import dashboard, webhooks

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("complaintesc")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    await open_pool(settings.database_url)
    # Load the risk model now (small, fast) so a broken model file fails at startup.
    pipeline.risk_model_factory()
    if settings.warm_models:
        log.info("loading text models...")
        await asyncio.to_thread(pipeline.text_scorer_factory)
        log.info("text models ready")
    yield
    await close_pool()


app = FastAPI(title="ComplaintEsc", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origins,
                   allow_methods=["*"], allow_headers=["*"])
app.include_router(webhooks.router)
app.include_router(dashboard.router)


@app.get("/api/health")
async def health():
    async with pool().connection() as conn:
        await conn.execute("SELECT 1")
    return {"status": "ok", "risk_model": pipeline.risk_model_factory().version}


@app.websocket("/ws")
async def websocket(ws: WebSocket):
    await hub.connect(ws)
    try:
        while True:
            await ws.receive_text()   # we only push; this just notices when the tab closes
    except WebSocketDisconnect:
        hub.disconnect(ws)
