import numpy as np
import pandas as pd
import pytest


def make_bars(n=300, start=100.0, drift=0.002, noise=0.01, seed=1):
    rng = np.random.default_rng(seed)
    rets = drift + noise * rng.standard_normal(n)
    close = start * np.exp(np.cumsum(rets))
    idx = pd.bdate_range("2024-01-01", periods=n)
    return pd.DataFrame({
        "Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1_000_000,
    }, index=idx)


@pytest.fixture
def uptrend():
    return make_bars(drift=0.003)


@pytest.fixture
def downtrend():
    return make_bars(drift=-0.004, start=200)
