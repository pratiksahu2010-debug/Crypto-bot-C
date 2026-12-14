from functools import cached_property
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    app_env: str = "development"
    host: str = "0.0.0.0"
    port: int = 10000
    log_level: str = "INFO"
    database_url: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    feedback_secret: str = ""
    public_base_url: str = ""
    universe_symbols: str = ""
    max_universe_size: int = 100
    candle_timeframe: str = "5m"
    candle_history: int = 3000
    max_candle_age_seconds: int = 420
    feed_stale_ratio: float = 0.25
    scan_enabled: bool = False
    tradingview_exchange_prefix: str = "DELTAIN"
    alert_retry_seconds: int = 10
    alert_batch_size: int = 20
    taker_fee_rate: float = 0.0005
    slippage_rate: float = 0.0002
    # Strategy defaults from the Bot C specification; all can be overridden via environment.
    alert_score_threshold: float = 7.0
    engine_setup_base_score: float = 7.0
    supporting_evidence_points: float = 1.0
    c1_reclaim_bars: int = 3
    c1_min_wick_ratio: float = 0.50
    rvol_support_threshold: float = 1.3
    c2_lookback_bars: int = 50
    c2_equal_pivot_atr: float = 0.15
    c2_sweep_min_atr: float = 0.05
    c2_sweep_max_atr: float = 1.0
    c2_reclaim_bars: int = 3
    c3_range_lookback: int = 20
    c3_max_range_atr: float = 3.0
    c3_reentry_bars: int = 2
    c4_min_rsi_divergence: float = 3.0
    c4_bearish_rsi_first_min: float = 60.0
    c4_bullish_rsi_first_max: float = 40.0
    strong_trend_adx: float = 30.0
    strong_trend_exhaustion_long_rsi: float = 40.0
    strong_trend_exhaustion_short_rsi: float = 60.0
    stop_buffer_atr: float = 0.1
    max_stop_atr: float = 1.5
    min_reward_risk: float = 1.5
    time_stop_candles: int = 8

    @cached_property
    def symbols(self) -> list[str]:
        values = [x.strip().upper() for x in self.universe_symbols.split(",") if x.strip()]
        if len(values) > self.max_universe_size:
            raise ValueError(f"UNIVERSE_SYMBOLS has {len(values)} entries; max is {self.max_universe_size}")
        if len(values) != len(set(values)):
            raise ValueError("UNIVERSE_SYMBOLS contains duplicates")
        return values

settings = Settings()
