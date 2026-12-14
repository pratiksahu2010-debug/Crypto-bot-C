# Bot C — CoinDCX Counter-Trend Reversal Signal Engine

Standalone, signal-only implementation of the C1–C4 strategy specification.

## Frozen scope
- CoinDCX USDT perpetual futures; fixed validated universe (up to 100 instruments).
- Completed 5-minute candles only; UTC timestamps; no lookahead.
- Four independent engines: C1 key-level sweep/reclaim, C2 equal-level sweep, C3 false breakout, C4 RSI divergence + structure shift.
- Neon PostgreSQL persistence, Telegram send-only alerts, signed feedback, backtesting and Render deployment.
- No order placement, no cross-engine signal suppression, no undocumented filters.

## Exchange integration
The official CoinDCX API reference documents the active USDT futures instruments endpoint, futures candle history endpoint, futures candle WebSocket channels, and Socket.IO transport. See https://docs.coindcx.com/.

## Status
Project workspace initialized. Implementation and acceptance tests are being added on the `develop/bot-c-production` branch. Do not deploy until CI and configuration checks pass.
