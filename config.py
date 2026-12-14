from functools import cached_property
from pydantic import model_validator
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
    signal_only: bool = True
    orders_enabled: bool = False
    tradingview_exchange_prefix: str = "DELTAIN"
    btc_context_symbol: str = "B-BTC_USDT"
    taker_delta_symbol_limit: int = 25
    hourly_level_near_atr: float = 0.25
    alert_retry_seconds: int = 10
    alert_batch_size: int = 20
    taker_fee_rate: float = 0.0005
    slippage_rate: float = 0.0002
    # Strategy defaults from the Bot C specification; all can be overridden via environment.
    min_closed_signals_for_optimization: int = 100
    alert_score_threshold: float = 7.0
    engine_setup_base_score: float = 7.0
    supporting_evidence_points: float = 1.0
    c1_reclaim_bars: int = 3
    c1_min_wick_ratio: float = 0.50
    rvol_support_threshold: float = 1.3
    rvol_lookback_days: int = 10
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

    @model_validator(mode="after")
    def validate_strategy_settings(self):
        if not self.signal_only or self.orders_enabled:
            raise ValueError("Bot C is signal-only; SIGNAL_ONLY must be true and ORDERS_ENABLED must be false")
        if self.candle_timeframe != "5m":
            raise ValueError("Bot C only supports completed 5m candles")
        if self.candle_history < 80 or self.max_candle_age_seconds < 1:
            raise ValueError("candle history/freshness settings are invalid")
        if self.alert_batch_size < 1 or self.alert_retry_seconds < 1:
            raise ValueError("alert batch/retry settings must be positive")
        if self.taker_fee_rate < 0 or self.slippage_rate < 0:
            raise ValueError("fee and slippage rates cannot be negative")
        if self.min_closed_signals_for_optimization < 1:
            raise ValueError("MIN_CLOSED_SIGNALS_FOR_OPTIMIZATION must be positive")
        if not 0 <= self.alert_score_threshold <= 10:
            raise ValueError("ALERT_SCORE_THRESHOLD must be between 0 and 10")
        if not 0 <= self.engine_setup_base_score <= 10 or not 0 <= self.supporting_evidence_points <= 10:
            raise ValueError("strategy score components must be between 0 and 10")
        if not 0 < self.feed_stale_ratio <= 1:
            raise ValueError("FEED_STALE_RATIO must be greater than 0 and at most 1")
        if not 0 <= self.taker_delta_symbol_limit <= 100:
            raise ValueError("TAKER_DELTA_SYMBOL_LIMIT must be between 0 and 100")
        if self.hourly_level_near_atr <= 0:
            raise ValueError("HOURLY_LEVEL_NEAR_ATR must be positive")
        if not self.btc_context_symbol.strip():
            raise ValueError("BTC_CONTEXT_SYMBOL cannot be blank")
        if not 1 <= self.max_universe_size <= 100:
            raise ValueError("MAX_UNIVERSE_SIZE must be between 1 and 100")
        if self.time_stop_candles < 1 or self.c1_reclaim_bars < 1 or self.c2_reclaim_bars < 1 or self.c3_reentry_bars < 1:
            raise ValueError("bar windows and time stop must be positive")
        if self.max_stop_atr <= 0 or self.min_reward_risk <= 0 or self.stop_buffer_atr < 0:
            raise ValueError("trade-management ATR/RR settings are invalid")
        if self.rvol_lookback_days < 3:
            raise ValueError("RVOL_LOOKBACK_DAYS must be at least 3")
        if self.c2_lookback_bars < 2 or self.c3_range_lookback < 2:
            raise ValueError("lookback settings are too small")
        if not 0 <= self.c1_min_wick_ratio <= 1:
            raise ValueError("C1 wick ratio must be between 0 and 1")
        if not 0 <= self.c2_sweep_min_atr < self.c2_sweep_max_atr:
            raise ValueError("C2 sweep ATR bounds are invalid")
        return self

    @cached_property
    def symbols(self) -> list[str]:
        values = [x.strip().upper() for x in self.universe_symbols.split(",") if x.strip()]
        if len(values) > self.max_universe_size:
            raise ValueError(f"UNIVERSE_SYMBOLS has {len(values)} entries; max is {self.max_universe_size}")
        if len(values) != len(set(values)):
            raise ValueError("UNIVERSE_SYMBOLS contains duplicates")
        return values

settings = Settings()
