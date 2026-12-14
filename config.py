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

    @cached_property
    def symbols(self) -> list[str]:
        values = [x.strip().upper() for x in self.universe_symbols.split(",") if x.strip()]
        if len(values) > self.max_universe_size:
            raise ValueError(f"UNIVERSE_SYMBOLS has {len(values)} entries; max is {self.max_universe_size}")
        if len(values) != len(set(values)):
            raise ValueError("UNIVERSE_SYMBOLS contains duplicates")
        return values

settings = Settings()
