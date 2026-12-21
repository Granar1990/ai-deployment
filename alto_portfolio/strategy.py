"""Turns indicators into a scored recommendation with plain-language reasons.

Score components (positive = bullish):
  trend      price vs 200-day SMA (+/-1), 50-day vs 200-day SMA (+/-1)
  momentum   MACD histogram sign and direction (+/-1)
  RSI        oversold <30 (+1 only in an uptrend), overbought >70 (-1 in a downtrend, -0.5 in an uptrend)
  bands      close below lower Bollinger band (+0.5 in an uptrend), above upper (-0.5)
Then a risk overlay can force TRIM/SELL: position too large a share of the
portfolio, or price under the ATR stop while the trend is down.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import pandas as pd

BUY, ADD, HOLD, TRIM, SELL, AVOID = "BUY", "ADD", "HOLD", "TRIM", "SELL", "AVOID"
MIN_BARS = 200


@dataclass
class Recommendation:
    symbol: str
    action: str
    score: float
    confidence: float           # 0..1, how many components agree with the score's direction
    price: float | None
    stop: float | None          # suggested protective stop (close - 2 x ATR)
    reasons: list[str] = field(default_factory=list)
    indicators: dict = field(default_factory=dict)
    held: bool = False
    weight: float | None = None  # share of the real portfolio's value
    override: str | None = None  # set when a risk rule changed the indicator-based action

    def to_dict(self) -> dict:
        return asdict(self)


def _f(x) -> float | None:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) else x


def evaluate(
    symbol: str,
    ind: pd.DataFrame,
    held: bool,
    cost_basis: float | None = None,
    weight: float | None = None,
    max_position_pct: float = 0.25,
) -> Recommendation:
    if ind is None or ind.empty:
        return Recommendation(symbol, HOLD, 0.0, 0.0, None, None, ["No price data available"], held=held, weight=weight)

    last, prev = ind.iloc[-1], ind.iloc[-2] if len(ind) > 1 else ind.iloc[-1]
    price = _f(last["Close"])
    snap = {k: _f(last.get(k)) for k in ["sma50", "sma200", "ema21", "rsi14", "macd", "macd_signal", "macd_hist", "bb_upper", "bb_lower", "atr14"]}
    atr_v = snap["atr14"]
    stop = round(price - 2 * atr_v, 2) if price and atr_v else None

    if len(ind) < MIN_BARS or snap["sma200"] is None:
        return Recommendation(
            symbol, HOLD, 0.0, 0.0, price, stop,
            [f"Only {len(ind)} days of history; need {MIN_BARS} for a full read"],
            snap, held, weight,
        )

    parts: list[tuple[float, str]] = []
    parts.append((1.0, "Price above 200-day average (long-term uptrend)") if price > snap["sma200"]
                 else (-1.0, "Price below 200-day average (long-term downtrend)"))
    parts.append((1.0, "50-day above 200-day average (golden-cross regime)") if snap["sma50"] > snap["sma200"]
                 else (-1.0, "50-day below 200-day average (death-cross regime)"))

    hist, prev_hist = snap["macd_hist"], _f(prev.get("macd_hist"))
    if hist is not None and prev_hist is not None:
        if hist > 0 and hist >= prev_hist:
            parts.append((1.0, "MACD positive and strengthening"))
        elif hist < 0 and hist <= prev_hist:
            parts.append((-1.0, "MACD negative and weakening"))
        else:
            parts.append((0.0, "MACD momentum turning"))

    # RSI is read against the long-term trend: an oversold reading is only a
    # dip worth buying in an uptrend, and overbought in an uptrend is a mild caution.
    r = snap["rsi14"]
    uptrend = price > snap["sma200"]
    if r is not None:
        if r < 30 and uptrend:
            parts.append((1.0, f"RSI {r:.0f}: oversold dip within an uptrend"))
        elif r < 30:
            parts.append((0.0, f"RSI {r:.0f}: oversold, but in a downtrend (no dip-buy)"))
        elif r > 70 and uptrend:
            parts.append((-0.5, f"RSI {r:.0f}: overbought, extended"))
        elif r > 70:
            parts.append((-1.0, f"RSI {r:.0f}: overbought bounce in a downtrend"))
        else:
            parts.append((0.0, f"RSI {r:.0f}: neutral"))

    if snap["bb_lower"] is not None and price < snap["bb_lower"]:
        parts.append((0.5, "Closed below lower Bollinger band (stretched down)") if uptrend
                     else (0.0, "Closed below lower Bollinger band, trend still down"))
    elif snap["bb_upper"] is not None and price > snap["bb_upper"]:
        parts.append((-0.5, "Closed above upper Bollinger band (stretched up)"))

    score = round(sum(p for p, _ in parts), 2)
    directional = [p for p, _ in parts if p != 0]
    agree = sum(1 for p in directional if (p > 0) == (score > 0)) if score != 0 else 0
    confidence = round(agree / len(directional), 2) if directional else 0.0
    reasons = [txt for _, txt in parts]

    if score >= 2.5:
        action = ADD if held else BUY
    elif score <= -2.5:
        action = SELL if held else AVOID
    elif score <= -1.0:
        action = TRIM if held else AVOID
    else:
        action = HOLD

    # Risk overlay for positions you own.
    override = None
    if held:
        downtrend = price < snap["sma200"]
        if weight is not None and weight > max_position_pct and action in (BUY, ADD, HOLD):
            action = TRIM
            override = f"Position is {weight:.0%} of portfolio, above the {max_position_pct:.0%} cap"
            reasons.append(override)
        if cost_basis and price < cost_basis * 0.8 and downtrend and action != SELL:
            action = SELL
            override = f"Down {1 - price / cost_basis:.0%} from cost basis in a downtrend"
            reasons.append(override)
        if action == ADD and weight is not None and weight >= max_position_pct:
            action = HOLD
            override = "Already at the position-size cap; not adding"
            reasons.append(override)

    return Recommendation(symbol, action, score, confidence, price, stop, reasons, snap, held, weight, override)
