# Bot C — CoinDCX Counter-Trend Liquidity Reversal Signal Engine

Standalone signal-only implementation of the Bot C C1–C4 strategy specification.

## Frozen operating scope

- CoinDCX USDT-margined perpetual futures.
- Fixed universe of up to 100 validated instruments. Runtime never refreshes or ranks the universe.
- Primary timeframe: completed 5-minute candles only.
- UTC timestamps; no fabricated candles or live-bar look-ahead.
- Four independent engines: C1 key-level sweep/reclaim, C2 equal-high/low sweep, C3 false breakout/breakdown, C4 RSI divergence plus mandatory structure shift.
- Neon PostgreSQL persistence, Telegram send-only alert delivery, signed feedback, signal outcome tracking, backtesting and Render deployment. The alert worker is event-driven: it loads pending alerts at startup, wakes on new signals, and sleeps until the next retry instead of polling Neon every few seconds.
- Optional context: signed 5-minute taker-volume delta from CoinDCX futures trades for the top 25 frozen-universe symbols by default, nearby fully completed 1-hour highs/lows derived from 12 completed 5-minute candles, and a BTC 5-minute EMA9/EMA21 opposition warning. These are supporting evidence/warnings only; missing context never blocks a qualifying engine signal.
- No order placement, no Bot A/B engine, no cross-engine suppression.

## CoinDCX integration

The feed uses CoinDCX's public futures endpoints and Socket.IO futures channels:
- Active USDT instruments: `/exchange/v1/derivatives/futures/data/active_instruments`.
- Instrument validation: `/exchange/v1/derivatives/futures/data/instrument`.
- Historical 5-minute futures candles: `/market_data/candlesticks` with `resolution=5` and `pcode=f`.
- Live candle channel: `{pair}_5m-futures`, event `candlestick`.

The live adapter waits until each candle's close timestamp plus a short finalization grace before passing it to the engines, respects the exchange's final-candle flag when supplied, validates OHLCV and timeframe, deduplicates completed candle events, and resubscribes after Socket.IO reconnects. Historical candles are sorted, deduplicated and filtered to completed 5-minute bars. Futures trade events are signed into a per-candle tick-rule volume-delta proxy (price uptick positive, downtick negative, unchanged price carries the last sign; the first trade has no inferred direction). CoinDCX documents the maker flag but does not define it as aggressor-side direction, so the proxy does not infer buyer/seller aggressor from that field. This is an optional 5-minute directional-volume proxy, not exchange-provided or tick-perfect cumulative CVD. Trade subscriptions are bounded by `TAKER_DELTA_SYMBOL_LIMIT` (default 25) to protect the Render free instance; BTC context is included when enabled.

Official reference: https://docs.coindcx.com/

## Fixed universe (one-time operation)

Install dependencies, then run once:

```bash
python scripts/freeze_universe.py --limit 100 --min-volume-field 1000000 --output universe.txt
```

The development branch workflow runs the freezer when its script/workflow is changed and commits the generated `universe.txt` plus `universe_liquidity.csv` to that branch. Live WebSocket smoke testing is a separate manual workflow and does not prevent universe generation. The manual **Actions → Freeze CoinDCX USDT perpetual universe → Run workflow** entry remains available for an explicitly requested refresh. There is no scheduled daily refresh.

The freezer:
1. Reads the active USDT futures list.
2. Reads the CoinDCX current-price map (direct or wrapped response shape) and ranks directly by CoinDCX's reported 24-hour volume field `v`. The public ticker schema labels `v` as 24-hour volume but does not specify its unit; the bot therefore does not multiply it by last price or claim it is USDT quote turnover.
3. Verifies each candidate's instrument status, perpetual kind and USDT margin currency.
4. Sorts by the reported volume field, applies the configured floor and writes `universe.txt` plus `universe_liquidity.csv`.
5. Never pads the list. If fewer than 100 pass, the universe remains smaller.

The reported volume field is a relative exchange-provided liquidity ranking metric; its units are not asserted to be USDT. Review the CSV and commit the frozen `universe.txt` before enabling scanning. The runtime validates the file but does not auto-refresh it. Alternatively set `UNIVERSE_SYMBOLS` to the fixed comma-separated list.

## Local setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill in:
- `DATABASE_URL`: Neon PostgreSQL connection string with SSL enabled.
- `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
- `FEEDBACK_SECRET`: at least 32 random characters.
- `PUBLIC_BASE_URL`: deployed service URL.
- `UNIVERSE_SYMBOLS` or a committed `universe.txt`.
- Optional `TRADINGVIEW_EXCHANGE_PREFIX`: leave blank unless you have verified the exact TradingView namespace for the CoinDCX futures pair; the previously used `DELTAIN` prefix is not assumed valid for CoinDCX.

Keep `SCAN_ENABLED=false` while configuring and verifying the service. The schema is applied at startup. To run locally:

```bash
uvicorn app:app --host 0.0.0.0 --port 10000
```

## Render

Use the included `render.yaml` as a Blueprint. Set the environment variables in the Render dashboard. Keep `SCAN_ENABLED=false` until the universe, credentials, WebSocket feed and database are verified. Then enable scanning for shadow/alert-only operation. `GET /ping` and `HEAD /ping` return an empty 204 response without database or exchange work. If you use an external uptime monitor to keep a free web service warm, ping `/ping` at a modest interval; this endpoint is intentionally not a market-data health check. `/health` reports scanner, database, socket and stale-symbol state; the feed watchdog sends one Telegram status alert per degraded-feed episode and rearms after recovery.

## Chronological walk-forward report

Prepare a CSV containing `open_time,open,high,low,close,volume` for one symbol, then run:

```bash
python scripts/walk_forward.py --csv BTCUSDT_5m.csv --symbol B-BTC_USDT --train-fraction 0.70 --output btc_walk_forward.json
```

This retains the training candles as indicator warmup, classifies trades by signal timestamp, and reports train and out-of-sample metrics overall, by engine and by direction. It is a validation report, not an optimizer. The live `/report` endpoint shows the per-engine 100-closed-signal gate; it never auto-tunes or applies settings. Any proposed change still needs out-of-sample evidence and explicit approval.

For a multi-symbol portfolio-style report, place one completed 5m OHLCV CSV per CoinDCX pair in a directory (filename must be the pair, e.g. `B-BTC_USDT.csv`) and run:

```bash
python scripts/portfolio_walk_forward.py --input-dir ./historical_5m --train-fraction 0.70 --output bot_c_portfolio_walk_forward.json
```

The report includes train/out-of-sample results overall, by engine, symbol and direction, plus each symbol's split. Its portfolio drawdown is an unweighted trade-event proxy: it does not simulate concurrent position sizing, capital limits or account-level exposure.

## Tests

```bash
PYTHONPATH=. pytest -q
python -m compileall -q .
```

CI runs compilation and tests on pushes and pull requests, then packages the tested source as a GitHub Actions artifact.

## Strategy and lifecycle

- Indicators are computed from completed 5-minute bars. Confirmed pivots are emitted on the third right-hand confirmation candle, so a historical prefix cannot see a pivot before it was knowable.
- Same-time-slot RVOL uses a vectorized rolling baseline of prior observations only.
- C1–C4 are evaluated independently; a qualifying engine result is not dropped because another engine fired.
- Score components are explicit in each signal diagnostic. The default mandatory engine-setup score is 7/10; one supporting-evidence vote can add 1 point. These weights are configurable starting values, not empirically optimized weights. The default alert threshold is 7/10.
- The default session-high/low proxy is the current UTC calendar-day high/low because the source specification does not name session windows. Session highs/lows are captured as they existed immediately before the candidate sweep candle, so the sweep candle cannot move its own reference level.
- Optional 5-minute taker-delta flips are sourced from actual futures trade events for the bounded subscribed symbols; missing historical or unsubscribed-symbol deltas remain null and never get fabricated. Optional 1-hour levels are built only from full hours containing all twelve completed 5-minute candles; the default proximity threshold is 0.25 ATR and is configurable. BTC opposition is a warning only and is attached only when BTC and the signal candle timestamps align exactly. It never vetoes or suppresses a signal.
- Recent 80-bar 5m gaps block new engine evaluation. During outcome recovery, open signals spanning a missing-candle interval are marked `DATA_GAP` (unknown), and are excluded from win-rate/expectancy calculations rather than being assigned a fabricated result.
- Stops are beyond the sweep extreme by 0.1 ATR, with a default maximum stop distance of 1.5 ATR. T1 is the documented reference-range midpoint, 50% is taken there, stop moves to breakeven, T2 is the opposite reference-range edge, and the time stop is eight completed candles.
- C3 measures its consolidation range from the 20 candles strictly before the breakout candle; the breakout candle itself is excluded from the range.
- The backtest uses next-candle-open entries, configured fees/slippage and stop-first handling when stop and target are both touched in one candle. The prepared-indicator replay uses causal pivot events and prior-only vectorized RVOL.

## Important limitations and release gate

This repository is a tested development build, not a claim of proven profitability or fully certified production operation.

- The Neon outage fallback is process memory. A Render restart while Neon is unavailable can lose buffered signals and alerts.
- Telegram delivery cannot be strictly exactly-once across a crash after Telegram accepts a message but before the database delivery mark is committed.
- CoinDCX live WebSocket behavior, the selected universe and Render/Neon operation still require live shadow validation.
- Historical performance must be evaluated out of sample and walk-forward. No parameter should be changed based on in-sample results alone. No parameter-search or optimizer has yet been certified against a real historical dataset.
- The observed-results report is descriptive. It does not auto-tune or suppress signals.

**Do not enable live scanning until the fixed universe is reviewed and live-feed shadow checks pass. No exchange order endpoints are called by this application.**
