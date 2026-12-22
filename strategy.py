from __future__ import annotations
import math
from dataclasses import dataclass
from typing import List, Dict, Any, Sequence


@dataclass(frozen=True)
class Candle:
    timestamp: int          # Unix seconds (UTC)
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class Signal:
    direction: int          # +1 long, -1 short, 0 flat
    strength: float         # 0.0 .. 1.0
    fast_ema: float
    slow_ema: float
    momentum: float
    volatility: float


def ema(values: Sequence[float], period: int) -> List[float]:
    """Exponential moving average. Returns list same length as values."""
    if period <= 0 or not values:
        return []
    alpha = 2.0 / (period + 1.0)
    result = [0.0] * len(values)
    result[0] = values[0]
    for i in range(1, len(values)):
        result[i] = alpha * values[i] + (1.0 - alpha) * result[i - 1]
    return result


def momentum(closes: Sequence[float], lookback: int) -> List[float]:
    """Momentum: close[i] / close[i-lookback] - 1. Returns list same length."""
    if lookback <= 0 or len(closes) <= lookback:
        return [0.0] * len(closes)
    result = [0.0] * len(closes)
    for i in range(lookback, len(closes)):
        if closes[i - lookback] != 0.0:
            result[i] = closes[i] / closes[i - lookback] - 1.0
    return result


def realized_vol(closes: Sequence[float], window: int = 24) -> List[float]:
    """Annualized realized volatility from log returns over window hours."""
    if window <= 1 or len(closes) < window:
        return [0.0] * len(closes)
    log_rets = [0.0] * len(closes)
    for i in range(1, len(closes)):
        if closes[i - 1] > 0.0 and closes[i] > 0.0:
            log_rets[i] = math.log(closes[i] / closes[i - 1])
    result = [0.0] * len(closes)
    for i in range(window, len(closes)):
        window_rets = log_rets[i - window + 1:i + 1]
        mean = sum(window_rets) / window
        var = sum((r - mean) ** 2 for r in window_rets) / window
        if var > 0.0:
            # Annualize: sqrt(24 * 365) for hourly data
            result[i] = math.sqrt(var) * math.sqrt(24.0 * 365.0)
    return result


def trend_signal(candles: List[Candle]) -> Signal:
    """Compute trend signal from hourly candles."""
    if len(candles) < 18:
        return Signal(0, 0.0, 0.0, 0.0, 0.0, 0.0)
    
    closes = [c.close for c in candles]
    fast_ema_series = ema(closes, 6)
    slow_ema_series = ema(closes, 18)
    mom_series = momentum(closes, 4)
    vol_series = realized_vol(closes, 24)
    
    fast_ema = fast_ema_series[-1]
    slow_ema = slow_ema_series[-1]
    mom = mom_series[-1]
    vol = vol_series[-1]
    
    # Direction from fast vs slow EMA, confirmed by 4h momentum sign
    ema_gap = fast_ema - slow_ema
    if ema_gap > 0 and mom > 0:
        direction = 1
    elif ema_gap < 0 and mom < 0:
        direction = -1
    else:
        direction = 0
    
    # Strength: EMA gap normalized by volatility, clamped to [0, 1]
    strength = 0.0
    if vol > 0.0 and direction != 0:
        raw_strength = abs(ema_gap) / (slow_ema * vol)
        strength = min(1.0, max(0.0, raw_strength))
    
    return Signal(
        direction=direction,
        strength=strength,
        fast_ema=fast_ema,
        slow_ema=slow_ema,
        momentum=mom,
        volatility=vol
    )


def position_fraction(signal: Signal, equity_drawdown: float) -> float:
    """Target position fraction of equity, capped at 0.04."""
    base = 0.03  # 3% base exposure
    max_frac = 0.04
    
    # Scale by signal strength
    frac = base * signal.strength
    
    # Reduce when volatility is high (annualized vol > 1.0)
    if signal.volatility > 1.0:
        frac *= 1.0 / signal.volatility
    
    # Reduce when drawdown grows (drawdown as positive fraction, e.g., 0.1 = 10%)
    if equity_drawdown > 0.0:
        frac *= max(0.0, 1.0 - equity_drawdown * 2.0)
    
    return min(max_frac, max(0.0, frac))


def slice_plan(target_qty: float, slices: int) -> List[str]:
    """Split target quantity into near-equal decimal-string quantities."""
    if slices <= 0 or target_qty <= 0.0:
        return []
    base = target_qty / slices
    remainder = target_qty - base * slices
    result = []
    for i in range(slices):
        qty = base + (1.0 if i < remainder else 0.0)
        # Format as decimal string with 8 decimal places, strip trailing zeros
        s = f"{qty:.8f}".rstrip('0').rstrip('.')
        if s == '' or s == '-':
            s = '0'
        result.append(s)
    return result


def risk_check(
    entry_price: float,
    mark_price: float,
    direction: int,
    stop_pct: float,
    take_pct: float
) -> str:
    """Return 'hold', 'stop', or 'take' based on adverse/excursion vs entry."""
    if direction == 0 or entry_price <= 0.0 or mark_price <= 0.0:
        return 'hold'
    
    pnl_pct = (mark_price - entry_price) / entry_price
    if direction == -1:
        pnl_pct = -pnl_pct
    
    if pnl_pct <= -stop_pct:
        return 'stop'
    if pnl_pct >= take_pct:
        return 'take'
    return 'hold'
