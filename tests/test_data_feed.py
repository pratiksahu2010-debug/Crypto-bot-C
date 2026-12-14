from datetime import datetime, timezone
from data_feed import normalize_candle_payload

BASE={"open":"100","high":"102","low":"99","close":"101","volume":"10"}

def test_normalizes_seconds_and_decimal_close_time():
    row=normalize_candle_payload("B-BTC_USDT",{**BASE,"open_time":1705514400,"close_time":1705514699.999})
    assert row["open_time"].timestamp()==1705514400
    assert abs(row["close_time"].timestamp()-1705514699.999)<0.001

def test_normalizes_millisecond_timestamps():
    row=normalize_candle_payload("B-BTC_USDT",{**BASE,"open_time":1705514400000,"close_time":1705514699999})
    assert row["open_time"].timestamp()==1705514400
    assert row["close_time"].timestamp()==1705514699.999

def test_missing_close_time_uses_five_minute_boundary():
    row=normalize_candle_payload("B-BTC_USDT",{**BASE,"open_time":1705514400})
    assert row["close_time"].timestamp()==1705514699.999
    assert row["open_time"].tzinfo==timezone.utc

def test_extracts_official_futures_candlestick_array_envelope():
    from data_feed import extract_candle_items
    item={**BASE,"open_time":1705514400,"close_time":1705514699.999,"pair":"B-BTC_USDT","duration":"5m"}
    items,channel=extract_candle_items({"data":[item],"channel":"B-BTC_USDT_5m-futures","pr":"futures"})
    assert len(items)==1
    assert items[0]["pair"]=="B-BTC_USDT"
    assert channel=="B-BTC_USDT_5m-futures"
