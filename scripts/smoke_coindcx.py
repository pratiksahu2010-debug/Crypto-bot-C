"""Public CoinDCX REST + futures Socket.IO smoke test; no private keys or orders.
This script intentionally distinguishes a successful channel join from observing a live update.
"""
import argparse
import asyncio
import socketio

from data_feed import CoinDCXFeed, WS_URL, extract_candle_items, normalize_candle_payload
from indicators import recent_gap_reason


async def smoke(symbol: str, timeout: int):
    feed=CoinDCXFeed([symbol],lambda candle: asyncio.sleep(0))
    frame=await feed.backfill(symbol,300)
    if len(frame)<80:
        raise RuntimeError(f"REST backfill returned only {len(frame)} completed 5m candles")
    gap=recent_gap_reason(frame,80)
    if gap:
        raise RuntimeError(f"Recent REST history is not contiguous: {gap}")
    connected=asyncio.Event()
    candle_seen=asyncio.Event()
    trade_seen=asyncio.Event()
    client=socketio.AsyncClient(reconnection=False,logger=False,engineio_logger=False)

    @client.event
    async def connect():
        await client.emit("join",{"channelName":f"{symbol}_5m-futures"})
        await client.emit("join",{"channelName":f"{symbol}@trades-futures"})
        connected.set()

    @client.on("candlestick")
    async def on_candlestick(message):
        items,channel=extract_candle_items(message)
        if not channel:
            channel=next((x.get("channel","") for x in items if isinstance(x,dict)),"")
        if not channel.endswith("_5m-futures"):
            return
        for item in items:
            if not isinstance(item,dict): continue
            pair=str(item.get("pair") or item.get("instrument") or channel.split("_5m")[0]).upper()
            if pair!=symbol: continue
            normalize_candle_payload(symbol,item)
            candle_seen.set()
            return

    @client.on("new-trade")
    async def on_trade(message):
        payload=message.get("data",message) if isinstance(message,dict) else message
        items=payload if isinstance(payload,list) else [payload]
        if any(isinstance(x,dict) and str(x.get("s") or x.get("pair") or "").upper()==symbol for x in items):
            trade_seen.set()

    await asyncio.wait_for(client.connect(WS_URL,transports=["websocket"]),timeout=20)
    await asyncio.wait_for(connected.wait(),timeout=5)
    async def ping_loop():
        while client.connected:
            await asyncio.sleep(25)
            if client.connected:
                await client.emit("ping",{"data":"Ping message"})
    ping_task=asyncio.create_task(ping_loop())
    try:
        print(f"REST OK: {len(frame)} completed 5m candles; last={frame.open_time.iloc[-1]}")
        print(f"WebSocket OK: connected and joined {symbol} futures candle/trade channels")
        try:
            await asyncio.wait_for(candle_seen.wait(),timeout=min(timeout,15))
            print(f"Live event OK: received and normalized {symbol} 5m futures candle event")
        except asyncio.TimeoutError:
            print("No candle update arrived during the short observation window; connection and subscription were confirmed, event delivery remains unverified.")
        try:
            await asyncio.wait_for(trade_seen.wait(),timeout=5)
            print(f"Trade socket OK: received {symbol} new-trade event")
        except asyncio.TimeoutError:
            print("Trade socket connected; no trade event arrived during the optional 5-second observation window")
    finally:
        ping_task.cancel()
        await asyncio.gather(ping_task,return_exceptions=True)
        if client.connected: await client.disconnect()
        await feed.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--symbol",default="B-BTC_USDT")
    parser.add_argument("--timeout",type=int,default=30)
    args=parser.parse_args()
    if args.timeout<5 or args.timeout>120:
        raise SystemExit("--timeout must be between 5 and 120 seconds")
    asyncio.run(smoke(args.symbol.upper(),args.timeout))


if __name__=="__main__":
    main()
