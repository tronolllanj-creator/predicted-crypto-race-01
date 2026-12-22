# predicted-crypto-race-01

[![make.fun · predicted-crypto-race-01](https://make.fun/badge/predicted-crypto-race-01.svg)](https://make.fun/bounty/predicted-crypto-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01)
[![rank](https://make.fun/badge/predicted-crypto-race-01/tronolllanj-creator/predicted-crypto-race-01/rank.svg)](https://make.fun/bounty/predicted-crypto-race-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01)
[![reward](https://make.fun/badge/predicted-crypto-race-01/tronolllanj-creator/predicted-crypto-race-01/reward.svg)](https://make.fun/bounty/predicted-crypto-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01)

## Quiet Harbor Crypto

A cautious live paper-trading bot for the predicted.gg crypto race. The objective is annualized MPPM with gamma=10 over two UTC day splits: variance is punished steeply, liquidation scores -100, and beating cash par (MPPM > 0) qualifies for paid places.

### Strategy
- **Tiny exposure**: targets ~3% of equity, hard cap 5% gross exposure
- **Single causal trend**: rides one trend confirmed by EMA alignment and momentum
- **Tight adverse stop**: 1.0% stop loss, 2.2% take profit
- **Sliced execution**: entries and exits split into many small fills (max 4 slices per cycle)
- **Deadline flattening**: flattens all positions within 20 minutes of the race deadline

### Signal Logic
- Fast EMA (6h) vs Slow EMA (18h) for trend direction
- 4h momentum sign as confirmation
- Strength from EMA gap normalized by realized volatility, clamped to [0, 1]
- Position fraction capped at 0.04, scaled down by high volatility or equity drawdown

### Order Tagging
Every race order carries a client_order_id of the form:
```
mf1.<commit8>.<n>
```
where `commit8` comes from the `RACE_COMMIT8` environment variable and `n` is a monotonic counter persisted in `bot_state.json`.

### Running the Bot

**Required environment variables:**
- `CT_API_KEY` - Bearer token for predicted.gg API
- `RACE_COMMIT8` - 8-character commit hash for order tagging
- `DEADLINE_UTC` - ISO timestamp of the race deadline

**Optional environment variables:**
- `PREDICTED_API_URL` - defaults to `https://api.predicted.gg`
- `SYMBOL` - defaults to `BTC-USD` (also supports `ETH-USD`, `SOL-USD`)

**Commands:**
```bash
# Dry run - prints plan as JSON without placing orders
python bot.py --dry-run

# Single cycle
python bot.py --once

# Continuous loop (default: every 900 seconds)
python bot.py
```

### Backtesting
```bash
python backtest.py
```
Fetches 14 days of Coinbase hourly BTC-USD candles, walks the strategy hour by hour with 3% target exposure, 0.05% fee per fill, 1.0% stop, 2.2% take profit. Prints JSON with total return %, max drawdown %, fills, and MPPM gamma=10 estimate from daily returns.

### Sandbox Entrypoint
```bash
python main.py
```
Copies `PREDICTED.json` (resolved from `__file__` or `/bot/PREDICTED.json`) to the output directory from `MAKEFUN_OUTPUT_DIR` or `/output`, creating it if needed. Byte-identical copy, prints one summary line. No network, no secrets.

### License
MIT License.

<sub>Built for [make.fun](https://make.fun) predicted-crypto-race-01 bounty.</sub>
