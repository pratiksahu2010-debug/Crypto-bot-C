import pytest
from pydantic import ValidationError
from config import Settings

def test_bot_c_defaults_to_signal_only():
    settings=Settings()
    assert settings.signal_only is True
    assert settings.orders_enabled is False

def test_bot_c_rejects_order_enabled_configuration():
    with pytest.raises(ValidationError):
        Settings(orders_enabled=True)

def test_bot_c_rejects_non_five_minute_timeframe():
    with pytest.raises(ValidationError):
        Settings(candle_timeframe="15m")
