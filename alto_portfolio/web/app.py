"""Dashboard API and page. Read-only: nothing here can change holdings or place orders."""
from __future__ import annotations

import math
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

INDEX = Path(__file__).with_name("index.html")


def _clean(v):
    return None if isinstance(v, float) and math.isnan(v) else v


def create_app(monitor) -> FastAPI:
    app = FastAPI(title="ALTO Portfolio", docs_url=None, redoc_url=None)

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return INDEX.read_text(encoding="utf-8")

    @app.get("/api/status")
    def status() -> dict:
        return monitor.status()

    @app.get("/api/recommendations")
    def recommendations() -> list[dict]:
        return monitor.store.latest_recommendations()

    @app.get("/api/history/{symbol}")
    def history(symbol: str) -> list[dict]:
        return monitor.store.recommendation_history(symbol)

    @app.get("/api/chart/{symbol}")
    def chart(symbol: str, days: int = 180) -> dict:
        df = monitor.indicator_frames.get(symbol.upper())
        if df is None:
            raise HTTPException(404, "No chart data yet; it appears after the next idle cycle")
        tail = df.tail(max(20, min(days, 750)))
        cols = ["Close", "sma50", "sma200", "bb_upper", "bb_lower", "rsi14"]
        return {
            "dates": [d.strftime("%Y-%m-%d") for d in tail.index],
            **{c: [_clean(float(x)) for x in tail[c]] for c in cols},
        }

    @app.get("/api/paper")
    def paper() -> dict:
        return monitor.paper.summary(monitor.last_prices)

    return app
