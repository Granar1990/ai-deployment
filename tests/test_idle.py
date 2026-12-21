from alto_portfolio.idle import IdleGate


def gate_with(values, **kw):
    it = iter(values)
    g = IdleGate(threshold_pct=20, window_seconds=50, sample_interval=10, busy_abort_pct=50, sampler=lambda: next(it), **kw)
    for _ in values:
        g.sample()
    return g


def test_not_idle_until_window_full():
    g = gate_with([1, 1, 1])
    assert not g.window_full and not g.is_idle()


def test_idle_below_threshold():
    assert gate_with([5, 10, 15, 12, 8]).is_idle()


def test_busy_above_threshold():
    assert not gate_with([5, 10, 60, 30, 20]).is_idle()


def test_window_rolls_forward():
    g = gate_with([90, 90, 90, 90, 90, 5, 5, 5, 5, 5])
    assert g.is_idle()


def test_recently_busy_uses_latest_samples():
    assert gate_with([5, 5, 5, 80, 90]).recently_busy()
    assert not gate_with([90, 90, 5, 5, 5]).recently_busy()
