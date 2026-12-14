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

import asyncio
import time
import pytest
from data_feed import CoinDCXFeed

@pytest.mark.asyncio
async def test_futures_candle_is_processed_only_after_close_and_once():
    received=[]
    feed=CoinDCXFeed(["B-BTC_USDT"],lambda candle: _append(received,candle))
    now=time.time()
    candle={"symbol":"B-BTC_USDT","open_time":datetime.fromtimestamp(now-299,tz=timezone.utc),
            "close_time":datetime.fromtimestamp(now+0.08,tz=timezone.utc),
            "open":100.0,"high":102.0,"low":99.0,"close":101.0,"volume":10.0}
    await feed._queue_until_closed(candle)
    assert received==[]
    await asyncio.sleep(0.18)
    assert len(received)==1
    changed={**candle,"close":101.5}
    await feed._queue_until_closed(changed)
    assert len(received)==1
    await feed.close()

async def _append(target,value):
    target.append(value)

def test_normalizes_compact_ohlc_fields_and_exchange_close_flag():
    row=normalize_candle_payload("B-BTC_USDT",{
        "t":1705514400000,"T":1705514699999,"o":"100","h":"102","l":"99",
        "c":"101","v":"10","x":True
    })
    assert row["open"]==100.0 and row["high"]==102.0
    assert row["close"]==101.0 and row["volume"]==10.0
    assert row["exchange_closed"] is True

def test_normalizes_compact_candle_without_exchange_final_flag():
    row=normalize_candle_payload("B-BTC_USDT",{
        "t":1705514400000,"T":1705514699999,"o":"100","h":"102","l":"99",
        "c":"101","v":"10"
    })
    assert row["exchange_closed"] is None
