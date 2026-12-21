"""SQLite storage for cycles, recommendations and the paper account."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS cycles (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL,
  note TEXT
);
CREATE TABLE IF NOT EXISTS recommendations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cycle_id INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  symbol TEXT NOT NULL,
  action TEXT NOT NULL,
  score REAL,
  confidence REAL,
  price REAL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rec_symbol ON recommendations(symbol, id);
CREATE TABLE IF NOT EXISTS paper_account (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  cash REAL NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_positions (
  symbol TEXT PRIMARY KEY,
  shares REAL NOT NULL,
  avg_cost REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_trades (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  symbol TEXT NOT NULL,
  side TEXT NOT NULL,
  shares REAL NOT NULL,
  price REAL NOT NULL,
  reason TEXT
);
CREATE TABLE IF NOT EXISTS equity_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  paper_equity REAL NOT NULL,
  real_value REAL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    # cycles
    def start_cycle(self) -> int:
        return self.execute("INSERT INTO cycles(started_at, status) VALUES (?, 'running')", (now(),)).lastrowid

    def finish_cycle(self, cycle_id: int, status: str, note: str = "") -> None:
        self.execute("UPDATE cycles SET finished_at=?, status=?, note=? WHERE id=?", (now(), status, note, cycle_id))

    def last_cycle(self) -> dict | None:
        rows = self.query("SELECT * FROM cycles ORDER BY id DESC LIMIT 1")
        return rows[0] if rows else None

    # recommendations
    def save_recommendation(self, cycle_id: int, rec: dict) -> None:
        self.execute(
            "INSERT INTO recommendations(cycle_id, created_at, symbol, action, score, confidence, price, payload)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (cycle_id, now(), rec["symbol"], rec["action"], rec["score"], rec["confidence"], rec["price"], json.dumps(rec)),
        )

    def latest_recommendations(self) -> list[dict]:
        rows = self.query(
            "SELECT r.* FROM recommendations r JOIN (SELECT symbol, MAX(id) mid FROM recommendations GROUP BY symbol) m"
            " ON r.id = m.mid ORDER BY r.symbol"
        )
        return [{**json.loads(r["payload"]), "created_at": r["created_at"]} for r in rows]

    def recommendation_history(self, symbol: str, limit: int = 50) -> list[dict]:
        return self.query(
            "SELECT created_at, action, score, confidence, price FROM recommendations WHERE symbol=? ORDER BY id DESC LIMIT ?",
            (symbol.upper(), limit),
        )
