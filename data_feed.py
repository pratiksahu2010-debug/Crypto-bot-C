import asyncio, logging, time
from datetime import datetime, timezone
import httpx
import pandas as pd
import socketio
from config import settings

log=logging.getLogger(__name__)
REST_CANDLES="https://public.coindcx.com/market_data/candlesticks"
WS_URL="wss://stream.coindcx.com"

def extract_candle_items(message):
    outer_channel=message.get("channel","") if isinstance(message,dict) else ""
    payload=message.get("data",message) if isinstance(message,dict) else message
    if isinstance(payload,dict) and isinstance(payload.get("data"),list):
        return payload["data"],payload.get("channel") or outer_channel
    if isinstance(payload,list):
        return payload,outer_channel
    if isinstance(payload,dict):
        return [payload],payload.get("channel") or outer_channel
    return [],outer_channel

def normalize_candle_payload(symbol: str, data: dict) -> dict:
    open_raw=float(data.get("open_time") or data.get("time") or data.get("t"))
    open_factor=1000 if open_raw<10**12 else 1
    open_ms=int(round(open_raw*open_factor))
    close_raw=data.get("close_time")
    if close_raw is None:
        close_ms=open_ms+300000-1
    else:
        close_value=float(close_raw)
        close_factor=1000 if close_value<10**12 else 1
        close_ms=int(round(close_value*close_factor))
    return {"symbol":symbol,"open_time":datetime.fromtimestamp(open_ms/1000,tz=timezone.utc),
            "close_time":datetime.fromtimestamp(close_ms/1000,tz=timezone.utc),
            "open":float(data["open"]),"high":float(data["high"]),"low":float(data["low"]),
            "close":float(data["close"]),"volume":float(data["volume"])}

class CoinDCXFeed:
    def __init__(self, symbols, on_closed_candle):
        self.symbols=symbols
        self.on_closed_candle=on_closed_candle
        self.sio=socketio.AsyncClient(reconnection=True,reconnection_attempts=0,reconnection_delay=1,reconnection_delay_max=30)
        self.last_event={}
        self._register()
    def _register(self):
        @self.sio.event
        async def connect():
            log.info("CoinDCX futures socket connected")
            for symbol in self.symbols:
                await self.sio.emit("join",{"channelName":f"{symbol}_5m-futures"})
        @self.sio.event
        async def disconnect():
            log.warning("CoinDCX futures socket disconnected")
        @self.sio.on("candlestick")
        async def candlestick(message):
            items,channel=extract_candle_items(message)
            for item in items:
                try:
                    if not isinstance(item,dict): continue
                    symbol=str(item.get("pair") or item.get("instrument") or channel.split("_5m")[0]).upper()
                    if symbol not in self.symbols: continue
                    duration=str(item.get("duration") or item.get("i") or "5m").lower()
                    if duration not in {"5m","5"}: continue
                    candle=normalize_candle_payload(symbol,item)
                    close_dt=candle["close_time"]
                    if close_dt.timestamp()>time.time()+2: continue
                    if time.time()-close_dt.timestamp()>settings.max_candle_age_seconds: continue
                    key=(symbol,candle["open_time"].isoformat())
                    fingerprint=(candle["open"],candle["high"],candle["low"],candle["close"],candle["volume"])
                    if self.last_event.get(key)==fingerprint: continue
                    self.last_event[key]=fingerprint
                    await self.on_closed_candle(candle)
                except Exception:
                    log.exception("Rejected malformed/stale CoinDCX futures candle item")
    async def backfill(self,symbol: str,limit: int=500) -> pd.DataFrame:
        end=int(time.time())
        start=end-limit*300
        params={"pair":symbol,"from":start,"to":end,"resolution":"5","pcode":"f"}
        async with httpx.AsyncClient(timeout=25) as client:
            r=await client.get(REST_CANDLES,params=params)
            r.raise_for_status()
            data=r.json()
        rows=data if isinstance(data,list) else data.get("data",[])
        frame=pd.DataFrame(rows)
        if frame.empty: return frame
        # Normalize official API field names and remove the still-forming candle.
        frame=frame.rename(columns={"time":"open_time","open_time":"open_time"})
        raw_time=pd.to_numeric(frame["open_time"],errors="coerce")
        unit="ms" if raw_time.dropna().median()>10**12 else "s"
        frame["open_time"]=pd.to_datetime(raw_time,unit=unit,utc=True,errors="coerce")
        frame=frame.dropna(subset=["open_time"])
        now=pd.Timestamp.now(tz="UTC")
        frame=frame[frame.open_time+pd.Timedelta(minutes=5)<=now]
        return frame[["open_time","open","high","low","close","volume"]].tail(limit).reset_index(drop=True)
    async def run(self):
        delay=1
        while True:
            try:
                if not self.sio.connected:
                    await self.sio.connect(WS_URL,transports=["websocket"],wait_timeout=20)
                await self.sio.wait()
                delay=1
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("CoinDCX socket connection failed; retrying in %ss",delay)
                await asyncio.sleep(delay)
                delay=min(delay*2,30)
    async def close(self):
        if self.sio.connected: await self.sio.disconnect()
