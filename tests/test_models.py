from datetime import datetime, timedelta, timezone
import pytest
from models import Candle

def test_candle_validates_ohlcv():
    now=datetime.now(timezone.utc)
    c=Candle("B-BTC_USDT",now,now+timedelta(minutes=5),100,102,99,101,10)
    c.validate()

def test_candle_rejects_inconsistent_high():
    now=datetime.now(timezone.utc)
    c=Candle("B-BTC_USDT",now,now+timedelta(minutes=5),100,99,98,101,10)
    with pytest.raises(ValueError): c.validate()
