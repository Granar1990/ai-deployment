"""Simulated (paper) account that acts on the recommendations. No real orders are ever placed."""
from __future__ import annotations

from .config import PaperSettings
from .holdings import Holding
from .store import Store, now


class PaperAccount:
    def __init__(self, store: Store, settings: PaperSettings) -> None:
        self.store = store
        self.s = settings

    def ensure_initialized(self, holdings: list[Holding], prices: dict[str, float]) -> None:
        if self.store.query("SELECT 1 FROM paper_account"):
            return
        self.store.execute("INSERT INTO paper_account(id, cash, created_at) VALUES (1, ?, ?)", (self.s.starting_cash, now()))
        if self.s.seed_with_holdings:
            for h in holdings:
                px = prices.get(h.symbol) or h.cost_basis
                if h.shares > 0 and px:
                    self.store.execute(
                        "INSERT INTO paper_positions(symbol, shares, avg_cost) VALUES (?,?,?)",
                        (h.symbol, h.shares, h.cost_basis or px),
                    )

    @property
    def cash(self) -> float:
        rows = self.store.query("SELECT cash FROM paper_account WHERE id=1")
        return rows[0]["cash"] if rows else 0.0

    def positions(self) -> dict[str, dict]:
        return {r["symbol"]: r for r in self.store.query("SELECT * FROM paper_positions WHERE shares > 0")}

    def equity(self, prices: dict[str, float]) -> float:
        return self.cash + sum(p["shares"] * prices.get(sym, p["avg_cost"]) for sym, p in self.positions().items())

    @staticmethod
    def _why(rec: dict) -> str:
        return f"{rec['action']}: {rec['override']}" if rec.get("override") else f"{rec['action']}: score {rec['score']}"

    def _traded_today(self, symbol: str) -> bool:
        today = now()[:10]
        return bool(self.store.query("SELECT 1 FROM paper_trades WHERE symbol=? AND substr(at,1,10)=?", (symbol, today)))

    def apply(self, rec: dict, prices: dict[str, float]) -> dict | None:
        """Acts on one recommendation; at most one trade per symbol per day."""
        symbol, action, price = rec["symbol"], rec["action"], rec.get("price")
        if not price or action in ("HOLD", "AVOID") or self._traded_today(symbol):
            return None
        with self.store.lock:
            pos = self.positions().get(symbol)
            equity = self.equity(prices)
            cash = self.cash
            if action in ("BUY", "ADD"):
                held_value = pos["shares"] * price if pos else 0.0
                room = max(0.0, self.s.max_position_pct * equity - held_value)
                spend = min(self.s.buy_fraction_of_equity * equity, cash - self.s.commission, room)
                shares = int(spend // price) if price > 1 else round(spend / price, 4)
                if shares <= 0:
                    return None
                return self._fill(symbol, "BUY", shares, price, self._why(rec), pos)
            if action in ("TRIM", "SELL") and pos:
                shares = pos["shares"] if action == "SELL" else max(1, int(pos["shares"] * self.s.trim_fraction))
                shares = min(shares, pos["shares"])
                return self._fill(symbol, "SELL", shares, price, self._why(rec), pos)
        return None

    def _fill(self, symbol: str, side: str, shares: float, price: float, reason: str, pos: dict | None) -> dict:
        value = shares * price
        if side == "BUY":
            new_shares = (pos["shares"] if pos else 0) + shares
            old_cost = pos["shares"] * pos["avg_cost"] if pos else 0.0
            avg = (old_cost + value) / new_shares
            self.store.execute(
                "INSERT INTO paper_positions(symbol, shares, avg_cost) VALUES (?,?,?)"
                " ON CONFLICT(symbol) DO UPDATE SET shares=excluded.shares, avg_cost=excluded.avg_cost",
                (symbol, new_shares, avg),
            )
            self.store.execute("UPDATE paper_account SET cash = cash - ? WHERE id=1", (value + self.s.commission,))
        else:
            remaining = pos["shares"] - shares
            if remaining <= 1e-9:
                self.store.execute("DELETE FROM paper_positions WHERE symbol=?", (symbol,))
            else:
                self.store.execute("UPDATE paper_positions SET shares=? WHERE symbol=?", (remaining, symbol))
            self.store.execute("UPDATE paper_account SET cash = cash + ? WHERE id=1", (value - self.s.commission,))
        trade = {"at": now(), "symbol": symbol, "side": side, "shares": shares, "price": price, "reason": reason}
        self.store.execute(
            "INSERT INTO paper_trades(at, symbol, side, shares, price, reason) VALUES (?,?,?,?,?,?)",
            tuple(trade.values()),
        )
        return trade

    def snapshot(self, prices: dict[str, float], real_value: float | None) -> None:
        self.store.execute(
            "INSERT INTO equity_snapshots(at, paper_equity, real_value) VALUES (?,?,?)",
            (now(), round(self.equity(prices), 2), None if real_value is None else round(real_value, 2)),
        )

    def summary(self, prices: dict[str, float]) -> dict:
        positions = [
            {**p, "price": prices.get(sym), "value": round(p["shares"] * prices.get(sym, p["avg_cost"]), 2)}
            for sym, p in sorted(self.positions().items())
        ]
        return {
            "cash": round(self.cash, 2),
            "equity": round(self.equity(prices), 2),
            "positions": positions,
            "trades": self.store.query("SELECT * FROM paper_trades ORDER BY id DESC LIMIT 100"),
            "equity_curve": self.store.query("SELECT at, paper_equity, real_value FROM equity_snapshots ORDER BY id"),
        }
