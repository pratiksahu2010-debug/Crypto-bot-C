from datetime import datetime, timedelta, timezone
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
    await asyncio.sleep(1.2)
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

@pytest.mark.asyncio
async def test_futures_trade_events_accumulate_signed_taker_delta_by_five_minute_bucket():
    feed=CoinDCXFeed(["B-BTC_USDT","B-ETH_USDT"],lambda candle: _append([],candle))
    stamp=1705514400000
    await feed._handle_trade_message({"data":[
        {"s":"B-BTC_USDT","T":stamp+1000,"q":"1.0","p":"100.0"},
        {"s":"B-BTC_USDT","T":stamp+2000,"q":"2.0","p":"100.5"},
        {"s":"B-BTC_USDT","T":stamp+3000,"q":"0.5","p":"100.4"},
        {"s":"B-BTC_USDT","T":stamp+4000,"q":"1.0","p":"100.4"},
        {"s":"B-ETH_USDT","T":stamp+5000,"q":"9.0","p":"200.0"}
    ]})
    key=("B-BTC_USDT",datetime.fromtimestamp(stamp/1000,tz=timezone.utc).isoformat())
    assert feed.trade_delta[key]==0.5
    await feed.close()

@pytest.mark.asyncio
async def test_taker_delta_ignores_symbols_outside_bounded_trade_subscription():
    symbols=[f"B-TOKEN{i}_USDT" for i in range(40)]
    feed=CoinDCXFeed(symbols,lambda candle: _append([],candle))
    await feed._handle_trade_message({"data":{"s":"B-TOKEN39_USDT","T":1705514400000,"q":"1","p":"100"}})
    assert feed.trade_delta=={}
    await feed.close()

@pytest.mark.asyncio
async def test_candle_dedup_cache_prunes_old_entries_per_symbol():
    received=[]
    feed=CoinDCXFeed(["B-BTC_USDT","B-ETH_USDT"],lambda candle: _append(received,candle))
    now=datetime.now(timezone.utc)
    old=(now-timedelta(minutes=40)).isoformat()
    feed.last_event[("B-BTC_USDT",old)]=(1,2,1,2,3)
    feed.last_event[("B-ETH_USDT",old)]=(1,2,1,2,3)
    candle={"symbol":"B-BTC_USDT","open_time":now-timedelta(minutes=5),
            "close_time":now-timedelta(seconds=1),"open":100.0,"high":101.0,
            "low":99.0,"close":100.5,"volume":10.0}
    key=(candle["symbol"],candle["open_time"].isoformat())
    feed.pending_candles[key]=candle
    await feed._finalize_pending(key)
    assert ("B-BTC_USDT",old) not in feed.last_event
    assert ("B-ETH_USDT",old) in feed.last_event
    assert len(received)==1
    await feed.close()
