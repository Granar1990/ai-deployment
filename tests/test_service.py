from fastapi.testclient import TestClient

from alto_portfolio.config import Settings
from alto_portfolio.idle import IdleGate
from alto_portfolio.service import Monitor
from alto_portfolio.web.app import create_app

from .conftest import make_bars


class FakePrices:
    def __init__(self, frames):
        self.frames = frames

    def history(self, symbol):
        df = self.frames.get(symbol)
        return (df, "live") if df is not None else (None, "none")


def build(tmp_path, cpu=5.0):
    (tmp_path / "h.csv").write_text("symbol,shares,cost_basis\nUP,10,100\nDN,10,400\nGONE,1,10\n")
    s = Settings(holdings_file=tmp_path / "h.csv", data_dir=tmp_path / "data", pause_file=tmp_path / "PAUSE")
    gate = IdleGate(sampler=lambda: cpu, window_seconds=10, sample_interval=5)
    prices = FakePrices({"UP": make_bars(drift=0.003), "DN": make_bars(drift=-0.004, start=200)})
    return Monitor(s, gate=gate, prices=prices)


def test_cycle_produces_recs_and_paper_trades(tmp_path):
    m = build(tmp_path)
    assert m.run_cycle(check_busy=False) == "ok"
    recs = {r["symbol"]: r for r in m.store.latest_recommendations()}
    assert set(recs) == {"UP", "DN", "GONE"}
    assert recs["DN"]["action"] in ("TRIM", "SELL")
    assert recs["GONE"]["action"] == "HOLD"
    trades = m.store.query("SELECT * FROM paper_trades")
    assert any(t["symbol"] == "DN" and t["side"] == "SELL" for t in trades)
    assert "no data for GONE" in m.store.last_cycle()["note"]


def test_one_paper_trade_per_symbol_per_day(tmp_path):
    m = build(tmp_path)
    m.run_cycle(check_busy=False)
    n = len(m.store.query("SELECT * FROM paper_trades"))
    m.run_cycle(check_busy=False)
    assert len(m.store.query("SELECT * FROM paper_trades")) == n


def test_cycle_aborts_when_busy(tmp_path):
    m = build(tmp_path, cpu=95.0)
    for _ in range(3):
        m.gate.sample()
    assert m.run_cycle(check_busy=True) == "aborted"
    assert m.store.last_cycle()["status"] == "aborted"


def test_api(tmp_path):
    m = build(tmp_path)
    m.run_cycle(check_busy=False)
    c = TestClient(create_app(m))
    assert c.get("/").status_code == 200
    assert c.get("/api/status").json()["last_cycle"]["status"] == "ok"
    assert len(c.get("/api/recommendations").json()) == 3
    chart = c.get("/api/chart/UP").json()
    assert len(chart["dates"]) == len(chart["Close"]) > 20
    assert c.get("/api/chart/NOPE").status_code == 404
    paper = c.get("/api/paper").json()
    assert paper["equity"] > 0 and paper["equity_curve"]
