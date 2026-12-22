import os
import sys
import json
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from strategy import Candle, Signal, trend_signal, position_fraction, slice_plan, risk_check


def env_required(name: str) -> str:
    val = os.getenv(name)
    if not val:
        sys.exit(f"missing required env {name}")
    return val


def env_optional(name: str, default: str) -> str:
    return os.getenv(name, default)


def fmt_decimal(value: float) -> str:
    """Format float to 8 decimal places, strip trailing zeros and dot."""
    d = Decimal(str(value)).quantize(Decimal('0.00000001'), rounding=ROUND_DOWN)
    s = format(d, 'f')
    if '.' in s:
        s = s.rstrip('0').rstrip('.')
    return s


def parse_decimal(s: str) -> float:
    return float(s)


def http_get(url: str, headers: Dict[str, str], timeout: int = 10) -> Any:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def http_post(url: str, headers: Dict[str, str], data: Dict[str, Any], timeout: int = 10) -> Any:
    body = json.dumps(data).encode()
    req = urllib.request.Request(url, data=body, headers=headers, method='POST')
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def fetch_candles(symbol: str) -> List[Candle]:
    url = f"https://api.exchange.coinbase.com/products/{symbol}/candles?granularity=3600"
    data = http_get(url, {'User-Agent': 'curl/8.5.0'})
    # data: [ts, low, high, open, close, volume] newest first
    candles = []
    for row in data:
        ts, low, high, open_, close, volume = row
        candles.append(Candle(
            timestamp=int(ts),
            open=float(open_),
            high=float(high),
            low=float(low),
            close=float(close),
            volume=float(volume)
        ))
    candles.sort(key=lambda c: c.timestamp)
    return candles[-200:]


def fetch_equity(api_url: str, api_key: str) -> float:
    url = f"{api_url}/v1/account"
    headers = {
        'User-Agent': 'curl/8.5.0',
        'Authorization': f'Bearer {api_key}'
    }
    data = http_get(url, headers)
    return parse_decimal(data['equity'])


def fetch_position_qty(api_url: str, api_key: str, symbol: str) -> float:
    url = f"{api_url}/v1/positions"
    headers = {
        'User-Agent': 'curl/8.5.0',
        'Authorization': f'Bearer {api_key}'
    }
    data = http_get(url, headers)
    for item in data.get('items', []):
        if item.get('symbol') == symbol:
            return parse_decimal(item['qty'])
    return 0.0


def place_order(api_url: str, api_key: str, client_order_id: str, symbol: str,
                side: str, qty: str) -> Dict[str, Any]:
    url = f"{api_url}/v1/orders"
    headers = {
        'User-Agent': 'curl/8.5.0',
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json'
    }
    data = {
        'client_order_id': client_order_id,
        'symbol': symbol,
        'asset_class': 'crypto',
        'side': side,
        'type': 'market',
        'time_in_force': 'gtc',
        'qty': qty
    }
    return http_post(url, headers, data)


def load_state(state_path: Path) -> Dict[str, Any]:
    if state_path.exists():
        with open(state_path) as f:
            return json.load(f)
    return {'order_counter': 0, 'peak_equity': 0.0}


def save_state(state_path: Path, state: Dict[str, Any]) -> None:
    with open(state_path, 'w') as f:
        json.dump(state, f)


def run_cycle(config: Dict[str, str], state: Dict[str, Any], dry_run: bool) -> Dict[str, Any]:
    symbol = config['symbol']
    api_url = config['api_url']
    api_key = config['api_key']
    commit8 = config['commit8']
    deadline = datetime.fromisoformat(config['deadline'].replace('Z', '+00:00'))
    now = datetime.now(timezone.utc)
    
    candles = fetch_candles(symbol)
    signal = trend_signal(candles)
    mark = candles[-1].close
    
    equity = fetch_equity(api_url, api_key)
    current_qty = fetch_position_qty(api_url, api_key, symbol)
    
    if equity > state['peak_equity']:
        state['peak_equity'] = equity
    drawdown = (state['peak_equity'] - equity) / state['peak_equity'] if state['peak_equity'] > 0 else 0.0
    
    if signal.direction == 1:
        frac = position_fraction(signal, drawdown)
        target_notional = equity * frac
        # hard cap 5% of equity
        if target_notional > equity * 0.05:
            target_notional = equity * 0.05
        target_qty = target_notional / mark
    else:
        target_qty = 0.0
    
    # deadline check: within 20 minutes
    if (deadline - now).total_seconds() <= 20 * 60:
        target_qty = 0.0
    
    # risk check while long
    if current_qty > 0:
        # need avg_cost from positions
        url = f"{api_url}/v1/positions"
        headers = {'User-Agent': 'curl/8.5.0', 'Authorization': f'Bearer {api_key}'}
        pos_data = http_get(url, headers)
        avg_cost = 0.0
        for item in pos_data.get('items', []):
            if item.get('symbol') == symbol:
                avg_cost = parse_decimal(item['avg_cost'])
                break
        if avg_cost > 0:
            risk = risk_check(avg_cost, mark, 1, 0.01, 0.022)
            if risk in ('stop', 'take'):
                target_qty = 0.0
    
    diff_qty = target_qty - current_qty
    diff_notional = abs(diff_qty) * mark
    
    orders = []
    action = 'hold'
    
    if diff_notional >= 25.0:
        side = 'buy' if diff_qty > 0 else 'sell'
        slices = slice_plan(abs(diff_qty), 4)
        
        for slice_qty_str in slices:
            slice_qty = parse_decimal(slice_qty_str)
            slice_notional = slice_qty * mark
            if slice_notional < 25.0:
                continue
            
            state['order_counter'] += 1
            client_order_id = f"mf1.{commit8}.{state['order_counter']}"
            
            if not dry_run:
                # sell only up to current qty
                if side == 'sell' and slice_qty > current_qty:
                    slice_qty = current_qty
                    slice_qty_str = fmt_decimal(slice_qty)
                if slice_qty > 0:
                    place_order(api_url, api_key, client_order_id, symbol, side, slice_qty_str)
                    current_qty -= slice_qty if side == 'sell' else -slice_qty
            
            orders.append({
                'client_order_id': client_order_id,
                'side': side,
                'qty': slice_qty_str
            })
        
        action = 'buy' if diff_qty > 0 else 'sell'
    
    result = {
        'timestamp': now.isoformat().replace('+00:00', 'Z'),
        'symbol': symbol,
        'mark_price': fmt_decimal(mark),
        'equity': fmt_decimal(equity),
        'signal': {
            'direction': signal.direction,
            'strength': signal.strength,
            'fast_ema': signal.fast_ema,
            'slow_ema': signal.slow_ema,
            'momentum': signal.momentum,
            'volatility': signal.volatility
        },
        'current_qty': fmt_decimal(current_qty),
        'target_qty': fmt_decimal(target_qty),
        'action': action,
        'orders': orders
    }
    
    return result


def main() -> None:
    dry_run = '--dry-run' in sys.argv
    once = '--once' in sys.argv
    
    config = {
        'api_key': env_required('CT_API_KEY'),
        'commit8': env_required('RACE_COMMIT8'),
        'deadline': env_required('DEADLINE_UTC'),
        'api_url': env_optional('PREDICTED_API_URL', 'https://api.predicted.gg'),
        'symbol': env_optional('SYMBOL', 'BTC-USD')
    }
    
    state_path = Path(__file__).with_name('bot_state.json')
    state = load_state(state_path)
    
    deadline_dt = datetime.fromisoformat(config['deadline'].replace('Z', '+00:00'))
    
    while True:
        now = datetime.now(timezone.utc)
        if now >= deadline_dt:
            break
        
        try:
            result = run_cycle(config, state, dry_run)
            print(json.dumps(result))
            if not dry_run:
                save_state(state_path, state)
        except Exception as e:
            print(json.dumps({'error': str(e)}), file=sys.stderr)
        
        if once:
            break
        
        sleep_secs = 900
        if (deadline_dt - datetime.now(timezone.utc)).total_seconds() < sleep_secs:
            sleep_secs = max(1, (deadline_dt - datetime.now(timezone.utc)).total_seconds())
        time.sleep(sleep_secs)


if __name__ == '__main__':
    main()
