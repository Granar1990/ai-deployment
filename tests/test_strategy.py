from alto_portfolio.indicators import compute_all
from alto_portfolio.strategy import evaluate


def test_uptrend_is_bullish(uptrend):
    rec = evaluate("UP", compute_all(uptrend), held=False)
    assert rec.score > 0
    assert rec.action in ("BUY", "HOLD")
    assert rec.stop < rec.price


def test_downtrend_held_is_reduced(downtrend):
    rec = evaluate("DN", compute_all(downtrend), held=True, cost_basis=200.0, weight=0.1)
    assert rec.score < 0
    assert rec.action in ("TRIM", "SELL")


def test_deep_loss_in_downtrend_forces_sell(downtrend):
    ind = compute_all(downtrend)
    rec = evaluate("DN", ind, held=True, cost_basis=float(ind["Close"].iloc[-1]) * 2, weight=0.1)
    assert rec.action == "SELL"
    assert any("cost basis" in r for r in rec.reasons)


def test_oversized_position_is_trimmed(uptrend):
    rec = evaluate("UP", compute_all(uptrend), held=True, weight=0.40, max_position_pct=0.25)
    assert rec.action == "TRIM"
    assert any("cap" in r for r in rec.reasons)


def test_short_history_holds(uptrend):
    rec = evaluate("NEW", compute_all(uptrend.tail(60)), held=True)
    assert rec.action == "HOLD" and rec.confidence == 0


def test_no_data():
    rec = evaluate("X", None, held=True)
    assert rec.action == "HOLD" and rec.price is None


def test_override_is_recorded(uptrend):
    rec = evaluate("UP", compute_all(uptrend), held=True, weight=0.40, max_position_pct=0.25)
    assert rec.override and "cap" in rec.override
    assert evaluate("UP", compute_all(uptrend), held=False).override is None
