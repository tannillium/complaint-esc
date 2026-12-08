"""WebSocket hub: pushes live events to every open dashboard.

Event shapes (JSON):
  {"type": "risk_updated",  "ticket_id": 12, "score": 74.2, "top_reasons": [...], ...}
  {"type": "message",       "ticket_id": 12, "message": {...}}
  {"type": "alert_created", "alert": {...}}
  {"type": "alert_updated", "alert": {...}}
  {"type": "ticket_updated","ticket_id": 12, "status": "resolved"}
  {"type": "settings",      "alert_threshold": 65}

v1 limit: the list of dashboards lives in this one process's memory. Running
several server processes would need a shared channel (e.g. Postgres
LISTEN/NOTIFY or Redis) so each process hears every event.
"""
from __future__ import annotations

import json
import logging

from fastapi import WebSocket

log = logging.getLogger(__name__)


class Hub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def broadcast(self, event: dict) -> None:
        data = json.dumps(event, default=str)   # default=str handles datetimes and Decimals
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except Exception:                    # closed tab, dropped network...
                log.info("dropping dead websocket")
                self.disconnect(ws)


hub = Hub()
