import asyncio, logging, time
from datetime import datetime, timedelta, timezone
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
    open_value=data.get("open_time",data.get("time",data.get("t")))
    if open_value is None: raise ValueError("candle has no open timestamp")
    open_raw=float(open_value)
    open_factor=1000 if open_raw<10**12 else 1
    open_ms=int(round(open_raw*open_factor))
    close_raw=data.get("close_time",data.get("T"))
    if close_raw is None:
        close_ms=open_ms+300000-1
    else:
        close_value=float(close_raw)
        close_factor=1000 if close_value<10**12 else 1
        close_ms=int(round(close_value*close_factor))
    def field(long_name,short_name):
        value=data.get(long_name,data.get(short_name))
        if value is None: raise ValueError(f"candle has no {long_name} value")
        return float(value)
    candle={"symbol":symbol,"open_time":datetime.fromtimestamp(open_ms/1000,tz=timezone.utc),
            "close_time":datetime.fromtimestamp(close_ms/1000,tz=timezone.utc),
            "open":field("open","o"),"high":field("high","h"),"low":field("low","l"),
            "close":field("close","c"),"volume":field("volume","v"),
            "exchange_closed":data.get("x") if isinstance(data.get("x"),bool) else None}
    if candle["close_time"]<=candle["open_time"] or not 299.0<=(
        candle["close_time"]-candle["open_time"]).total_seconds()<=301.0:
        raise ValueError("CoinDCX candle timestamps do not describe a five-minute bar")
    prices=(candle["open"],candle["high"],candle["low"],candle["close"])
    if any(not pd.notna(x) or x<=0 for x in prices) or candle["volume"]<0:
        raise ValueError("CoinDCX candle contains invalid OHLCV values")
    if candle["high"]<max(candle["open"],candle["close"],candle["low"]):
        raise ValueError("CoinDCX candle high is inconsistent")
    if candle["low"]>min(candle["open"],candle["close"],candle["high"]):
        raise ValueError("CoinDCX candle low is inconsistent")
    return candle

class CoinDCXFeed:
    def __init__(self, symbols, on_closed_candle):
        self.symbols=symbols
        self.trade_symbols=list(dict.fromkeys(symbols[:settings.taker_delta_symbol_limit] +
            ([settings.btc_context_symbol] if settings.taker_delta_symbol_limit>0 else [])))
        self.on_closed_candle=on_closed_candle
        self.trade_delta={}
        self.last_trade_price={}
        self.last_trade_sign={}
        self.last_trade_timestamp={}
        self.sio=socketio.AsyncClient(reconnection=True,reconnection_attempts=0,reconnection_delay=1,reconnection_delay_max=30)
        self.last_event={}
        self.pending_candles={}
        self.close_tasks={}
        self.last_event_at={}
        self.last_error=None
        self.last_connected_at=None
        self.ping_task=None
        self._register()
    def _register(self):
        @self.sio.event
        async def connect():
            self.last_error=None
            self.last_connected_at=datetime.now(timezone.utc)
            if self.ping_task is None or self.ping_task.done():
                self.ping_task=asyncio.create_task(self._ping_loop())
            log.info("CoinDCX futures socket connected")
            for symbol in self.symbols:
                await self.sio.emit("join",{"channelName":f"{symbol}_5m-futures"})
            for symbol in self.trade_symbols:
                await self.sio.emit("join",{"channelName":f"{symbol}@trades-futures"})
        @self.sio.event
        async def disconnect():
            self.last_error="CoinDCX futures socket disconnected"
            task=self.ping_task
            self.ping_task=None
            if task and task is not asyncio.current_task(): task.cancel()
            log.warning("CoinDCX futures socket disconnected")
        @self.sio.on("new-trade")
        async def new_trade(message):
            await self._handle_trade_message(message)
        @self.sio.on("candlestick")
        async def candlestick(message):
            items,channel=extract_candle_items(message)
            for item in items:
                try:
                    if not isinstance(item,dict): continue
                    if not channel.endswith("_5m-futures"): continue
                    symbol=str(item.get("pair") or item.get("instrument") or channel.split("_5m")[0]).upper()
                    if symbol not in self.symbols: continue
                    duration=str(item.get("duration") or item.get("i") or channel.rsplit("_",1)[-1].removesuffix("-futures")).lower()
                    if duration not in {"5m","5"}: continue
                    candle=normalize_candle_payload(symbol,item)
                    now=time.time()
                    if candle["open_time"].timestamp()>now+2 or candle["close_time"].timestamp()>now+302:
                        log.warning("Rejected future CoinDCX candle symbol=%s open=%s close=%s",symbol,candle["open_time"],candle["close_time"])
                        continue
                    await self._queue_until_closed(candle)
                except Exception:
                    log.exception("Rejected malformed CoinDCX futures candle item")
    async def _ping_loop(self):
        while self.sio.connected:
            await asyncio.sleep(25)
            if not self.sio.connected: break
            try:
                await self.sio.emit("ping",{"data":"Ping message"})
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("CoinDCX WebSocket application-level ping failed")
                break
    async def _queue_until_closed(self,candle):
        symbol=candle["symbol"]
        key=(symbol,candle["open_time"].isoformat())
        self.pending_candles[key]=candle
        delay=candle["close_time"].timestamp()-time.time()
        if delay>0:
            if key not in self.close_tasks:
                self.close_tasks[key]=asyncio.create_task(self._finalize_after_close(key,delay+1.0))
            return
        task=self.close_tasks.pop(key,None)
        if task and task is not asyncio.current_task():
            task.cancel()
        await self._finalize_pending(key)
    async def _finalize_after_close(self,key,delay):
        try:
            await asyncio.sleep(max(0.0,delay))
            await self._finalize_pending(key)
        except asyncio.CancelledError:
            raise
        finally:
            self.close_tasks.pop(key,None)
    async def _finalize_pending(self,key):
        candle=self.pending_candles.pop(key,None)
        if candle is None: return
        close_ts=candle["close_time"].timestamp()
        if close_ts>time.time()+0.1: return
        if candle.get("exchange_closed") is False:
            log.debug("Ignoring non-final CoinDCX candle symbol=%s open=%s",candle["symbol"],candle["open_time"])
            return
        if time.time()-close_ts>settings.max_candle_age_seconds: return
        fingerprint=(candle["open"],candle["high"],candle["low"],candle["close"],candle["volume"])
        if key in self.last_event: return
        # Keep only a short deduplication horizon per symbol; do not let the
        # global cache grow with the full 100-symbol universe over many days.
        cutoff=candle["open_time"]-timedelta(minutes=15)
        self.last_event={k:v for k,v in self.last_event.items()
                         if k[0]!=candle["symbol"] or datetime.fromisoformat(k[1])>=cutoff}
        candle["taker_delta"]=self.trade_delta.pop(key,None)
        await self.on_closed_candle(candle)
        cutoff=candle["open_time"]-timedelta(minutes=15)
        self.trade_delta={k:v for k,v in self.trade_delta.items()
                          if k[0]!=candle["symbol"] or datetime.fromisoformat(k[1])>=cutoff}
        self.last_event[key]=fingerprint
        self.last_event_at[candle["symbol"]]=time.time()
    async def _handle_trade_message(self,message):
        payload=message.get("data",message) if isinstance(message,dict) else message
        items=payload if isinstance(payload,list) else [payload]
        for item in items:
            if not isinstance(item,dict): continue
            symbol=str(item.get("s") or item.get("pair") or "").upper()
            if symbol not in self.trade_symbols: continue
            try:
                quantity=float(item.get("q",item.get("quantity")))
                price=float(item.get("p",item.get("price")))
                raw_time=float(item.get("T",item.get("timestamp")))
                timestamp=raw_time/1000 if raw_time>=10**12 else raw_time
                if quantity<=0 or price<=0 or not pd.notna(quantity) or not pd.notna(price): continue
                if timestamp<self.last_trade_timestamp.get(symbol,0): continue
                previous=self.last_trade_price.get(symbol)
                if previous is None: sign=0
                elif price>previous: sign=1
                elif price<previous: sign=-1
                else: sign=self.last_trade_sign.get(symbol,0)
                self.last_trade_price[symbol]=price
                self.last_trade_timestamp[symbol]=timestamp
                if sign==0: continue
                self.last_trade_sign[symbol]=sign
                stamp=datetime.fromtimestamp(timestamp,tz=timezone.utc)
                bucket=stamp.replace(minute=(stamp.minute//5)*5,second=0,microsecond=0)
                key=(symbol,bucket.isoformat())
                self.trade_delta[key]=self.trade_delta.get(key,0.0)+sign*quantity
                cutoff=bucket-timedelta(minutes=15)
                self.trade_delta={k:v for k,v in self.trade_delta.items()
                                  if k[0]!=symbol or datetime.fromisoformat(k[1])>=cutoff}
            except (TypeError,ValueError,OverflowError):
                log.debug("Ignoring malformed CoinDCX futures trade event: %s",item)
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
        for col in ("open","high","low","close","volume"):
            frame[col]=pd.to_numeric(frame[col],errors="coerce")
        frame=frame.dropna(subset=["open","high","low","close","volume"])
        frame=frame.sort_values("open_time").drop_duplicates("open_time",keep="last").reset_index(drop=True)
        now=pd.Timestamp.now(tz="UTC")
        frame=frame[frame.open_time+pd.Timedelta(minutes=5)<=now]
        return frame[["open_time","open","high","low","close","volume"]].tail(limit).reset_index(drop=True)
    async def run(self):
        delay=1
        while True:
            try:
                if not self.sio.connected:
                    await self.sio.connect(WS_URL,transports=["websocket"])
                await self.sio.wait()
                delay=1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error=f"{type(exc).__name__}: {exc}"[:500]
                log.exception("CoinDCX socket connection failed; retrying in %ss",delay)
                await asyncio.sleep(delay)
                delay=min(delay*2,30)
    async def close(self):
        if self.ping_task:
            self.ping_task.cancel()
            await asyncio.gather(self.ping_task,return_exceptions=True)
            self.ping_task=None
        for task in list(self.close_tasks.values()):
            task.cancel()
        if self.close_tasks:
            await asyncio.gather(*self.close_tasks.values(),return_exceptions=True)
        self.close_tasks.clear()
        self.pending_candles.clear()
        self.trade_delta.clear()
        self.last_trade_price.clear()
        self.last_trade_sign.clear()
        self.last_trade_timestamp.clear()
        if self.sio.connected: await self.sio.disconnect()
