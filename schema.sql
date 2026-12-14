CREATE TABLE IF NOT EXISTS signals (
  signal_id TEXT PRIMARY KEY,
  engine TEXT NOT NULL,
  symbol TEXT NOT NULL,
  direction TEXT NOT NULL CHECK (direction IN ('LONG','SHORT')),
  candle_time TIMESTAMPTZ NOT NULL,
  entry DOUBLE PRECISION NOT NULL,
  stop_loss DOUBLE PRECISION NOT NULL,
  target_1 DOUBLE PRECISION NOT NULL,
  target_2 DOUBLE PRECISION NOT NULL,
  score DOUBLE PRECISION NOT NULL,
  reason TEXT NOT NULL,
  diagnostics JSONB NOT NULL DEFAULT '{}'::jsonb,
  status TEXT NOT NULL DEFAULT 'OPEN',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE(engine, symbol, direction, candle_time)
);
CREATE TABLE IF NOT EXISTS alert_queue (
  id BIGSERIAL PRIMARY KEY,
  signal_id TEXT NOT NULL REFERENCES signals(signal_id),
  payload JSONB NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  delivered_at TIMESTAMPTZ,
  last_error TEXT
);
CREATE INDEX IF NOT EXISTS alert_queue_pending_idx ON alert_queue(next_attempt_at) WHERE delivered_at IS NULL;
CREATE TABLE IF NOT EXISTS feedback (
  signal_id TEXT PRIMARY KEY REFERENCES signals(signal_id),
  value TEXT NOT NULL CHECK (value IN ('good','early','late','bad')),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS candle_audit (
  symbol TEXT NOT NULL,
  open_time TIMESTAMPTZ NOT NULL,
  close_time TIMESTAMPTZ NOT NULL,
  source TEXT NOT NULL,
  PRIMARY KEY(symbol, open_time)
);
