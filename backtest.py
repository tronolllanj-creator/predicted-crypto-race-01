import json
import urllib.request
import urllib.error
import time
import sys
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_DOWN
from typing import List, Dict, Any, Optional
import math

def fetch_candles(symbol: str = "BTC-USD", days: int = 14, granularity: int = 3600) -> List[Dict[str, Any]]:
    """Fetch hourly candles from Coinbase public API."""
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    start_str = start.isoformat(timespec='seconds').replace('+00:00', 'Z')
    end_str = end.isoformat(timespec='seconds').replace('+00:00', 'Z')
    url = f"https://api.exchange.coinbase.com/products/{symbol}/candles?start={start_str}&end={end_str}&granularity={granularity}"
    req = urllib.request.Request(url, headers={'User-Agent': 'QuietHarbor/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.URLError as e:
        print(f"Failed to fetch candles: {e}", file=sys.stderr)
        sys.exit(1)
    # Coinbase returns [time, low, high, open, close, volume] oldest first
    candles = []
    for row in data:
        ts = datetime.fromtimestamp(row[0], tz=timezone.utc)
        candles.append({
            'timestamp': ts,
            'open': Decimal(str(row[3])),
            'high': Decimal(str(row[2])),
            'low': Decimal(str(row[1])),
            'close': Decimal(str(row[4])),
            'volume': Decimal(str(row[5]))
        })
    candles.sort(key=lambda c: c['timestamp'])
    return candles

def ema(values: List[Decimal], period: int) -> List[Optional[Decimal]]:
    """Exponential moving average."""
    if not values or period <= 0:
        return [None] * len(values)
    k = Decimal(2) / Decimal(period + 1)
    result = [None] * len(values)
    ema_val = values[0]
    result[0] = ema_val
    for i in range(1, len(values)):
        ema_val = values[i] * k + ema_val * (Decimal(1) - k)
        result[i] = ema_val
    return result

def momentum(closes: List[Decimal], lookback: int) -> List[Optional[Decimal]]:
    """Momentum: close / close[lookback] - 1."""
    result = [None] * len(closes)
    for i in range(lookback, len(closes)):
        if closes[i - lookback] != 0:
            result[i] = closes[i] / closes[i - lookback] - Decimal(1)
    return result

def realized_vol(closes: List[Decimal], window: int = 24) -> List[Optional[Decimal]]:
    """Realized volatility (std dev of log returns) over window."""
    if len(closes) < 2:
        return [None] * len(closes)
    log_rets = [None] * len(closes)
    for i in range(1, len(closes)):
        if closes[i-1] > 0:
            log_rets[i] = (closes[i] / closes[i-1]).ln()
    result = [None] * len(closes)
    for i in range(window, len(closes)):
        window_rets = [r for r in log_rets[i-window+1:i+1] if r is not None]
        if len(window_rets) >= 2:
            mean = sum(window_rets) / len(window_rets)
            var = sum((r - mean) ** 2 for r in window_rets) / (len(window_rets) - 1)
            result[i] = var.sqrt() * Decimal(math.sqrt(24 * 365))  # annualized
    return result

def trend_signal(candles: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute trend signal from candles."""
    if len(candles) < 18:
        return {'direction': 0, 'strength': Decimal('0'), 'fast_ema': None, 'slow_ema': None,
                'momentum': None, 'volatility': None}
    closes = [c['close'] for c in candles]
    fast_ema_vals = ema(closes, 6)
    slow_ema_vals = ema(closes, 18)
    mom_vals = momentum(closes, 4)
    vol_vals = realized_vol(closes, 24)
    
    fast = fast_ema_vals[-1]
    slow = slow_ema_vals[-1]
    mom = mom_vals[-1]
    vol = vol_vals[-1] if vol_vals[-1] is not None else Decimal('0.01')
    
    direction = 0
    if fast is not None and slow is not None and mom is not None:
        if fast > slow and mom > 0:
            direction = 1
        elif fast < slow and mom < 0:
            direction = -1
    
    strength = Decimal('0')
    if fast is not None and slow is not None and vol > 0:
        gap = abs(fast - slow) / slow
        strength = _dmin(gap / vol, Decimal('1'))
    
    return {
        'direction': direction,
        'strength': strength,
        'fast_ema': fast,
        'slow_ema': slow,
        'momentum': mom,
        'volatility': vol
    }

def position_fraction(signal: Dict[str, Any], equity_drawdown: Decimal) -> Decimal:
    """Target position fraction capped at 0.04, scaled by vol and drawdown."""
    base = Decimal('0.03')  # 3% target
    strength = signal.get('strength', Decimal('0'))
    vol = signal.get('volatility', Decimal('0.01'))
    
    # Scale by strength
    frac = base * strength
    
    # Vol scaling: reduce when vol > 50% annualized
    if vol > Decimal('0.5'):
        frac *= Decimal('0.5') / vol
    
    # Drawdown scaling: reduce linearly from 0 at 0% DD to 0 at 10% DD
    if equity_drawdown > 0:
        frac *= max(Decimal('0'), Decimal('1') - equity_drawdown / Decimal('0.1'))
    
    return min(frac, Decimal('0.04'))

def slice_plan(target_qty: Decimal, slices: int) -> List[str]:
    """Split target quantity into near-equal decimal-string quantities."""
    if slices <= 0 or target_qty == 0:
        return []
    base = (target_qty / Decimal(slices)).quantize(Decimal('0.00000001'), rounding=ROUND_DOWN)
    if base == 0:
        return []
    plan = [str(base)] * slices
    remainder = target_qty - base * slices
    i = 0
    while remainder > Decimal('0.00000001') and i < slices:
        add = min(remainder, Decimal('0.00000001'))
        plan[i] = str(Decimal(plan[i]) + add)
        remainder -= add
        i += 1
    return plan

def risk_check(entry_price: Decimal, mark_price: Decimal, direction: int,
               stop_pct: Decimal, take_pct: Decimal) -> str:
    """Return 'hold', 'stop', or 'take'."""
    if direction == 0 or entry_price == 0:
        return 'hold'
    pnl_pct = (mark_price - entry_price) / entry_price * Decimal(direction)
    if pnl_pct <= -stop_pct:
        return 'stop'
    if pnl_pct >= take_pct:
        return 'take'
    return 'hold'

def _dmin(a, b): return a if a < b else b

def run_backtest() -> Dict[str, Any]:
    candles = fetch_candles("BTC-USD", 14, 3600)
    if len(candles) < 24:
        print("Insufficient candles", file=sys.stderr)
        sys.exit(1)
    
    equity = Decimal('100000')
    peak_equity = equity
    position = Decimal('0')  # BTC quantity
    entry_price = Decimal('0')
    fills = 0
    fee_rate = Decimal('0.0005')  # 0.05%
    stop_pct = Decimal('0.01')    # 1.0%
    take_pct = Decimal('0.022')   # 2.2%
    
    daily_returns = []
    day_start_equity = equity
    last_day = candles[0]['timestamp'].date()
    
    for i in range(1, len(candles)):
        c = candles[i]
        mark_price = c['close']
        
        # Check day boundary for daily returns
        curr_day = c['timestamp'].date()
        if curr_day != last_day:
            day_ret = (equity - day_start_equity) / day_start_equity
            daily_returns.append(float(day_ret))
            day_start_equity = equity
            last_day = curr_day
        
        # Update peak equity and drawdown
        if equity > peak_equity:
            peak_equity = equity
        drawdown = (peak_equity - equity) / peak_equity if peak_equity > 0 else Decimal('0')
        
        # Risk check on existing position
        if position != 0:
            direction = 1 if position > 0 else -1
            risk = risk_check(entry_price, mark_price, direction, stop_pct, take_pct)
            if risk in ('stop', 'take'):
                # Flatten in up to 4 slices
                slices = min(4, max(1, int(abs(position) / Decimal('0.001')) + 1))
                for _ in range(slices):
                    if position == 0:
                        break
                    slice_qty = (abs(position) / Decimal(slices)).quantize(Decimal('0.00000001'), rounding=ROUND_DOWN)
                    if slice_qty == 0:
                        slice_qty = abs(position)
                    notional = slice_qty * mark_price
                    fee = notional * fee_rate
                    equity -= fee
                    position = Decimal('0') if direction > 0 else position + slice_qty
                    position = Decimal('0') if direction < 0 else position - slice_qty
                    fills += 1
                entry_price = Decimal('0')
                continue
        
        # Compute signal on available history
        hist_candles = candles[:i+1]
        signal = trend_signal(hist_candles)
        target_frac = position_fraction(signal, drawdown)
        target_notional = equity * target_frac
        current_notional = abs(position) * mark_price
        
        # Determine target position
        if signal['direction'] == 0:
            target_position = Decimal('0')
        else:
            target_position = (target_notional / mark_price).quantize(Decimal('0.00000001'), rounding=ROUND_DOWN)
            if signal['direction'] < 0:
                target_position = -target_position
        
        # Trade toward target
        diff = target_position - position
        if abs(diff) * mark_price >= Decimal('25'):  # min notional 25 USD
            slices = min(4, max(1, int(abs(diff) / Decimal('0.001')) + 1))
            plan = slice_plan(abs(diff), slices)
            for qty_str in plan:
                qty = Decimal(qty_str)
                if qty == 0:
                    continue
                notional = qty * mark_price
                if notional < Decimal('25'):
                    continue
                fee = notional * fee_rate
                equity -= fee
                if diff > 0:
                    if position >= 0:
                        # Adding to long or opening long
                        new_entry = (entry_price * abs(position) + mark_price * qty) / (abs(position) + qty) if position != 0 else mark_price
                        entry_price = new_entry
                    else:
                        # Reducing short
                        pass
                    position += qty
                else:
                    if position <= 0:
                        # Adding to short or opening short
                        new_entry = (entry_price * abs(position) + mark_price * qty) / (abs(position) + qty) if position != 0 else mark_price
                        entry_price = new_entry
                    else:
                        # Reducing long
                        pass
                    position -= qty
                fills += 1
    
    # Final day return
    day_ret = (equity - day_start_equity) / day_start_equity
    daily_returns.append(float(day_ret))
    
    # Calculate metrics
    total_return_pct = float((equity - Decimal('100000')) / Decimal('100000') * 100)
    max_dd_pct = float((peak_equity - equity) / peak_equity * 100) if peak_equity > 0 else 0.0
    
    # MPPM gamma=10 estimate from daily returns
    # MPPM = (1 + mean_daily_return)^252 - 1 - 0.5 * gamma * variance_daily * 252
    # Using the predicted.gg style: annualized MPPM with gamma=10
    if len(daily_returns) >= 2:
        mean_daily = sum(daily_returns) / len(daily_returns)
        var_daily = sum((r - mean_daily) ** 2 for r in daily_returns) / (len(daily_returns) - 1)
        gamma = 10
        # Annualize
        ann_mean = (1 + mean_daily) ** 252 - 1
        ann_var = var_daily * 252
        mppm = ann_mean - 0.5 * gamma * ann_var
    else:
        mppm = 0.0
    
    return {
        "total_return_pct": round(total_return_pct, 4),
        "max_drawdown_pct": round(max_dd_pct, 4),
        "fills": fills,
        "mppm_gamma10": round(mppm, 6)
    }

if __name__ == "__main__":
    result = run_backtest()
    print(json.dumps(result))
