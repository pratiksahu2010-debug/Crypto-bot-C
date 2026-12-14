from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

@dataclass(frozen=True)
class Candle:
    symbol: str
    open_time: datetime
    close_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float

    def validate(self) -> None:
        values = (self.open, self.high, self.low, self.close, self.volume)
        if any(v != v for v in values):
            raise ValueError("OHLCV contains NaN")
        if min(self.open, self.high, self.low, self.close) <= 0 or self.volume < 0:
            raise ValueError("OHLCV values out of range")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high is inconsistent")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("low is inconsistent")
        if self.close_time <= self.open_time:
            raise ValueError("candle close_time must follow open_time")

@dataclass
class TradePlan:
    entry: float
    stop_loss: float
    target_1: float
    target_2: float
    risk_per_unit: float
    reward_risk_t1: float
    time_stop_candles: int = 8
    partial_exit_fraction: float = 0.5

@dataclass
class EngineResult:
    engine: str
    symbol: str
    direction: str | None
    candle_time: datetime
    reason: str
    score: float = 0.0
    plan: TradePlan | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)

@dataclass
class Signal:
    signal_id: str
    engine: str
    symbol: str
    direction: str
    candle_time: datetime
    entry: float
    stop_loss: float
    target_1: float
    target_2: float
    score: float
    reason: str
    status: str = "OPEN"
