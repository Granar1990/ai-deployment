import numpy as np
import pandas as pd

from alto_portfolio.indicators import atr, bollinger, compute_all, rsi, sma


def test_sma_matches_manual_mean():
    s = pd.Series(range(1, 11), dtype=float)
    assert sma(s, 5).iloc[-1] == np.mean([6, 7, 8, 9, 10])
    assert sma(s, 5).iloc[:4].isna().all()


def test_rsi_bounds_and_extremes():
    rising = pd.Series(np.arange(1, 60, dtype=float))
    falling = rising[::-1].reset_index(drop=True)
    assert rsi(rising).iloc[-1] == 100.0
    assert rsi(falling).iloc[-1] < 1.0
    mixed = pd.Series(100 + np.sin(np.arange(200) / 3) * 5)
    vals = rsi(mixed).dropna()
    assert ((vals >= 0) & (vals <= 100)).all()


def test_bollinger_band_order(uptrend):
    bb = bollinger(uptrend["Close"]).dropna()
    assert (bb["bb_upper"] >= bb["bb_mid"]).all() and (bb["bb_mid"] >= bb["bb_lower"]).all()


def test_atr_positive(uptrend):
    assert (atr(uptrend).dropna() > 0).all()


def test_compute_all_columns(uptrend):
    out = compute_all(uptrend)
    for col in ["sma50", "sma200", "rsi14", "macd_hist", "bb_upper", "atr14"]:
        assert col in out and not np.isnan(out[col].iloc[-1])
