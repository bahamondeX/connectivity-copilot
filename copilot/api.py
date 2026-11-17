import json
import os
from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware

from .diagnosis import diagnose
from .store import Store


def create_app(path=None):
    store = Store(path or os.environ.get("COPILOT_DB", "data/copilot.db"))
    app = FastAPI(title="Connectivity Copilot", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
        allow_methods=["GET"],
    )

    @app.get("/health")
    def health():
        return {"status": "ok", "storage": "sqlite-local", "cloud_deployed": False}

    @app.get("/measurements")
    def measurements(limit: int = Query(default=200, ge=1, le=1000)):
        return {"items": store.rows(limit), "total_stored": store.count(), "limit": limit}

    @app.get("/diagnosis")
    def diagnosis():
        return diagnose(store.rows())

    @app.get("/routing-context")
    def routing_context():
        path = Path(os.environ.get("COPILOT_ROUTING_CONTEXT", "data/public/ripe-prefix.json"))
        return (
            json.loads(path.read_text())
            if path.exists()
            else {"available": False, "reason": "No public context captured"}
        )

    return app


app = create_app()
