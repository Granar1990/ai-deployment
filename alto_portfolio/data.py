"""Daily price history from yfinance, cached on disk so a failed fetch falls back to the last copy."""
from __future__ import annotations

import logging
import time
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

COLUMNS = ["Open", "High", "Low", "Close", "Volume"]


class PriceSource:
    def __init__(self, cache_dir: Path, period: str = "2y", max_age_seconds: int = 900) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.period = period
        self.max_age_seconds = max_age_seconds

    def _cache_path(self, symbol: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in symbol)
        return self.cache_dir / f"{safe}.csv"

    def _read_cache(self, symbol: str) -> pd.DataFrame | None:
        p = self._cache_path(symbol)
        if not p.exists():
            return None
        df = pd.read_csv(p, index_col=0, parse_dates=True)
        return df if not df.empty else None

    def history(self, symbol: str) -> tuple[pd.DataFrame | None, str]:
        """Returns (bars, source) where source is 'live', 'cache' or 'stale-cache'."""
        p = self._cache_path(symbol)
        if p.exists() and time.time() - p.stat().st_mtime < self.max_age_seconds:
            return self._read_cache(symbol), "cache"
        try:
            df = self._download(symbol)
        except Exception as exc:  # network trouble, rate limit, delisted symbol...
            log.warning("Price fetch failed for %s: %s", symbol, exc)
            df = None
        if df is not None and not df.empty:
            df.to_csv(p)
            return df, "live"
        cached = self._read_cache(symbol)
        return cached, ("stale-cache" if cached is not None else "none")

    def _download(self, symbol: str) -> pd.DataFrame | None:
        import yfinance as yf

        df = yf.Ticker(symbol).history(period=self.period, interval="1d", auto_adjust=True)
        if df is None or df.empty:
            return None
        df = df[[c for c in COLUMNS if c in df.columns]].dropna(subset=["Close"])
        df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
        df.index.name = "Date"
        return df
