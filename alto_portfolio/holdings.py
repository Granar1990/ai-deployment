"""Loads your real holdings from a CSV or JSON file."""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Holding:
    symbol: str
    shares: float
    cost_basis: float | None = None  # per share


def _parse(row: dict) -> Holding:
    symbol = str(row.get("symbol", "")).strip().upper()
    if not symbol:
        raise ValueError(f"Holding without a symbol: {row}")
    shares = float(row.get("shares", 0) or 0)
    if shares < 0:
        raise ValueError(f"{symbol}: shares cannot be negative")
    cb = row.get("cost_basis")
    cost = float(cb) if cb not in (None, "") else None
    return Holding(symbol, shares, cost)


def load_holdings(path: str | Path) -> list[Holding]:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Holdings file not found: {path}")
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data["holdings"] if isinstance(data, dict) else data
    else:
        with path.open(newline="", encoding="utf-8-sig") as f:
            rows = [r for r in csv.DictReader(f) if any((v or "").strip() for v in r.values())]
    merged: dict[str, Holding] = {}
    for h in map(_parse, rows):
        if h.symbol in merged:  # same ticker listed twice (e.g. two accounts): combine
            old = merged[h.symbol]
            total = old.shares + h.shares
            cost = None
            if old.cost_basis is not None and h.cost_basis is not None and total:
                cost = (old.cost_basis * old.shares + h.cost_basis * h.shares) / total
            merged[h.symbol] = Holding(h.symbol, total, cost)
        else:
            merged[h.symbol] = h
    return list(merged.values())
