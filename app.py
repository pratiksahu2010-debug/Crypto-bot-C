import asyncio, hashlib, logging, math, time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from fastapi import FastAPI, Query, HTTPException
from fastapi.responses import HTMLResponse, Response
import pandas as pd
from config import settings
from data_feed import CoinDCXFeed
from engines import evaluate_symbol
from indicators import recent_gap_reason
from feedback import verify
from state_store import Store
from telegram_alerts import Telegram
from universe import validate_universe

logging.basicConfig(level=getattr(logging,settings.log_level.upper(),logging.INFO),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log=logging.getLogger("bot-c")
runtime={"store":None,"telegram":None,"feed":None,"task":None,"queue_task":None,"monitor_task":None,"alert_event":None,
         "frames":{},"symbols":[],"feed_symbols":[],"last_candle":{},"symbol_errors":{},"feed_error":None,"started":False}

def _btc_opposition_context(symbol: str, direction: str, candle_time):
    if symbol==settings.btc_context_symbol: return None
    btc=runtime["frames"].get(settings.btc_context_symbol)
    if btc is None or len(btc)<21: return None
    times=pd.to_datetime(btc.open_time,utc=True)
    aligned=btc[times==pd.Timestamp(candle_time)]
    if aligned.empty: return None
    last_index=aligned.index[-1]
    closes=btc.loc[:last_index,"close"].astype(float)
    ema9=closes.ewm(span=9,adjust=False,min_periods=9).mean().iloc[-1]
    ema21=closes.ewm(span=21,adjust=False,min_periods=21).mean().iloc[-1]
    if pd.isna(ema9) or pd.isna(ema21) or ema9==ema21: return None
    trend="BULLISH" if ema9>ema21 else "BEARISH"
    opposes=(direction=="LONG" and trend=="BEARISH") or (direction=="SHORT" and trend=="BULLISH")
    return {"symbol":settings.btc_context_symbol,"trend":trend,"ema9":float(ema9),
            "ema21":float(ema21),"opposes_signal":bool(opposes)}


async def _dispatch_candle(candle):
    symbol=candle["symbol"]
    frame=runtime["frames"].get(symbol)
    row={k:candle[k] for k in ("open_time","open","high","low","close","volume")}
    row["taker_delta"]=candle.get("taker_delta")
    if frame is None:
        try:
            frame=await runtime["feed"].backfill(symbol,settings.candle_history)
            if len(frame)<80:
                reason=f"insufficient recovered history: {len(frame)} candles"
                runtime["symbol_errors"][symbol]=reason
                log.warning("Symbol %s remains unavailable: %s",symbol,reason)
                return
            runtime["frames"][symbol]=frame
        except Exception as exc:
            runtime["symbol_errors"][symbol]=f"historical backfill failed: {exc}"
            log.exception("Symbol %s remains unavailable: retrying history recovery on a later candle",symbol)
            return
    if not frame.empty:
        previous=pd.Timestamp(frame.open_time.iloc[-1])
        current=pd.Timestamp(candle["open_time"])
        delta=current-previous
        if delta<pd.Timedelta(0): return
        if delta!=pd.Timedelta(minutes=5):
            log.warning("Candle gap for %s: %s; refreshing historical candles without fabricating bars",symbol,delta)
            try:
                refreshed=await runtime["feed"].backfill(symbol,settings.candle_history)
                if len(refreshed)>=80: frame=refreshed
                else:
                    reason=f"gap recovery returned insufficient history: {len(refreshed)} candles"
                    runtime["symbol_errors"][symbol]=reason
                    log.error("Symbol %s paused: %s",symbol,reason)
                    return
            except Exception as exc:
                runtime["symbol_errors"][symbol]=f"gap recovery failed: {exc}"
                log.exception("Symbol %s paused: gap recovery failed",symbol)
                return
    frame=pd.concat([frame,pd.DataFrame([row])],ignore_index=True)
    frame=frame.drop_duplicates("open_time",keep="last").sort_values("open_time").tail(settings.candle_history).reset_index(drop=True)
    runtime["frames"][symbol]=frame
    runtime["last_candle"][symbol]=candle["close_time"]
    gap_reason=recent_gap_reason(frame,80)
    if gap_reason: runtime["symbol_errors"][symbol]=gap_reason
    else: runtime["symbol_errors"].pop(symbol,None)
    # BTC may be subscribed as a context-only feed when it is outside the frozen scan universe.
    if symbol not in runtime["symbols"]:
        return
    try:
        try:
            await runtime["store"].recover_history(symbol,frame)
        except Exception as exc:
            log.warning("Outcome update deferred because Neon is unavailable: %s",exc)
            runtime["store"].pool=None
            runtime["store"].retry_after=time.monotonic()+10.0
        results=evaluate_symbol(symbol,frame)
        for result in results:
            if result.direction is None or result.plan is None: continue
            btc_context=_btc_opposition_context(symbol,result.direction,result.candle_time)
            if btc_context is not None:
                result.diagnostics["btc_context"]=btc_context
                if btc_context["opposes_signal"]:
                    result.diagnostics["market_warning"]="BTC 5m EMA9/EMA21 trend opposes signal"
            key=f"{result.engine}|{symbol}|{result.direction}|{result.candle_time.isoformat()}"
            sid=hashlib.sha256(key.encode()).hexdigest()[:32]
            saved=await runtime["store"].save_signal_and_queue(sid,result)
            if saved and runtime.get("alert_event"): runtime["alert_event"].set()
    except Exception:
        log.exception("Engine evaluation failed for %s",symbol)

async def _queue_worker():
    event=runtime["alert_event"]
    while True:
        try:
            rows=await runtime["store"].pending_alerts(settings.alert_batch_size)
            for row in rows:
                try:
                    await runtime["telegram"].send(row["payload"])
                    await runtime["store"].mark_delivered(row["id"],row["signal_id"])
                except Exception as exc:
                    await runtime["store"].mark_failed(row["id"],str(exc))
                    log.warning("Telegram delivery queued for retry: %s",exc)
            delay=await runtime["store"].next_retry_delay()
            if delay is None:
                await event.wait()
            else:
                try: await asyncio.wait_for(event.wait(),timeout=max(0.5,delay))
                except asyncio.TimeoutError: pass
            event.clear()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Alert queue worker failed")
            try: await asyncio.wait_for(event.wait(),timeout=60)
            except asyncio.TimeoutError: pass
            event.clear()


async def _feed_monitor():
    alerted=False
    await asyncio.sleep(60)
    while True:
        try:
            feed=runtime.get("feed")
            if settings.scan_enabled and feed:
                now=time.time()
                stale=set(runtime["symbols"])-set(runtime["last_candle"])
                stale.update(k for k,v in runtime["last_candle"].items()
                             if k in runtime["symbols"] and now-v.timestamp()>settings.max_candle_age_seconds)
                threshold=max(1,math.ceil(len(runtime["symbols"])*min(1.0,max(0.01,settings.feed_stale_ratio))))
                degraded=(not feed.sio.connected) or len(stale)>=threshold
                if degraded and not alerted:
                    sample=", ".join(sorted(stale)[:12]) or "not yet receiving completed candles"
                    message=("⚠️ CoinDCX Bot C market feed degraded. "
                             f"Socket connected: {feed.sio.connected}. "
                             f"Stale/unavailable symbols: {len(stale)}/{len(runtime['symbols'])}. "
                             f"Examples: {sample}. Scanner remains signal-only.")
                    await runtime["telegram"].send_status(message)
                    alerted=True
                elif not degraded:
                    alerted=False
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Feed health monitor could not send or evaluate a status alert")
        await asyncio.sleep(30)

@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.database_url:
        runtime["store"]=Store(settings.database_url)
        await runtime["store"].connect()
    elif settings.scan_enabled:
        raise RuntimeError("DATABASE_URL is required when SCAN_ENABLED=true")
    runtime["telegram"]=Telegram()
    await runtime["telegram"].start()
    runtime["alert_event"]=asyncio.Event()
    if settings.scan_enabled:
        if runtime["store"] is None: raise RuntimeError("Neon database is not initialized")
        if not settings.telegram_bot_token or not settings.telegram_chat_id:
            raise RuntimeError("Telegram send-only credentials are required when scanning")
        if len(settings.feedback_secret)<32: raise RuntimeError("FEEDBACK_SECRET must contain at least 32 characters")
        if not settings.public_base_url: raise RuntimeError("PUBLIC_BASE_URL is required for feedback buttons")
        symbols=await validate_universe()
        runtime["symbols"]=symbols
        feed_symbols=list(dict.fromkeys(symbols+[settings.btc_context_symbol]))
        runtime["feed_symbols"]=feed_symbols
        feed=CoinDCXFeed(feed_symbols,_dispatch_candle)
        runtime["feed"]=feed
        semaphore=asyncio.Semaphore(5)
        async def load_history(symbol):
            async with semaphore:
                try:
                    frame=await feed.backfill(symbol,settings.candle_history)
                    if len(frame)>=80:
                        runtime["frames"][symbol]=frame
                        gap_reason=recent_gap_reason(frame,80)
                        if gap_reason: runtime["symbol_errors"][symbol]=gap_reason
                        if symbol in runtime["symbols"]:
                            await runtime["store"].recover_history(symbol,frame)
                        runtime["last_candle"][symbol]=pd.Timestamp(frame.open_time.iloc[-1]).to_pydatetime()+pd.Timedelta(minutes=5)
                    else:
                        runtime["symbol_errors"][symbol]=f"insufficient startup history: {len(frame)} candles"
                        log.warning("Symbol %s not evaluated: only %s historical candles",symbol,len(frame))
                except Exception as exc:
                    runtime["symbol_errors"][symbol]=f"startup history backfill failed: {exc}"
                    log.error("Symbol %s not evaluated: historical backfill failed: %s",symbol,exc)
        await asyncio.gather(*(load_history(symbol) for symbol in feed_symbols))
        runtime["queue_task"]=asyncio.create_task(_queue_worker())
        runtime["task"]=asyncio.create_task(feed.run())
        runtime["monitor_task"]=asyncio.create_task(_feed_monitor())
        runtime["started"]=True
    yield
    for task_name in ("task","queue_task","monitor_task"):
        task=runtime.get(task_name)
        if task:
            task.cancel()
            try: await task
            except asyncio.CancelledError: pass
    if runtime["feed"]: await runtime["feed"].close()
    if runtime["telegram"]: await runtime["telegram"].close()
    if runtime["store"]: await runtime["store"].close()

app=FastAPI(title="Bot C — CoinDCX Reversal Signal Engine",version="0.1.0",lifespan=lifespan)

@app.get("/ping",include_in_schema=False)
async def ping(): return Response(status_code=204)
@app.head("/ping",include_in_schema=False)
async def ping_head(): return Response(status_code=204)
@app.get("/health")
async def health():
    now=time.time()
    stale=set(runtime["symbols"])-set(runtime["last_candle"])
    stale.update(k for k,v in runtime["last_candle"].items()
                 if k in runtime["symbols"] and now-v.timestamp()>settings.max_candle_age_seconds)
    feed_connected=bool(runtime["feed"] and runtime["feed"].sio.connected)
    database_connected=bool(runtime["store"] and runtime["store"].pool)
    threshold=max(1,math.ceil(len(runtime["symbols"])*min(1.0,max(0.01,settings.feed_stale_ratio))))
    degraded=settings.scan_enabled and (not feed_connected or len(stale)>=threshold or not database_connected)
    return {"service":"bot-c-coindcx","status":"degraded" if degraded else "ok","scan_enabled":settings.scan_enabled,
            "scanner_started":runtime["started"],"universe_size":len(runtime["symbols"]),
            "symbols_with_history":sum(1 for s in runtime["symbols"] if s in runtime["frames"]),
            "feed_symbols":len(runtime["feed_symbols"]),
            "btc_context_history_available":settings.btc_context_symbol in runtime["frames"],
            "database_connected":database_connected,
            "feed_connected":feed_connected,
            "feed_last_connected_utc":runtime["feed"].last_connected_at.isoformat() if runtime["feed"] and runtime["feed"].last_connected_at else None,
            "last_candle_utc":{k:v.isoformat() for k,v in runtime["last_candle"].items()},
            "stale_symbols":sorted(stale),"unevaluable_symbols":dict(runtime["symbol_errors"]),
            "feed_error":runtime["feed"].last_error if runtime["feed"] else runtime["feed_error"]}
@app.get("/stats")
async def stats():
    if runtime["store"] is None: raise HTTPException(status_code=503,detail="Database unavailable")
    data=await runtime["store"].stats()
    if data.get("database")=="unavailable": raise HTTPException(status_code=503,detail="Database unavailable")
    return data

@app.get("/report")
async def report():
    if runtime["store"] is None: raise HTTPException(status_code=503,detail="Database unavailable")
    data=await runtime["store"].stats()
    if data.get("database")=="unavailable": raise HTTPException(status_code=503,detail="Database unavailable")
    closed_by_engine={x["engine"]:int(x["closed"] or 0) for x in data["by_engine"]}
    eligible=[engine for engine,count in closed_by_engine.items()
              if count>=settings.min_closed_signals_for_optimization]
    return {"report_type":"observed_signal_outcomes","warning":"Live results are descriptive, not a profitability guarantee.",
            "overall":data["overall"],"by_engine":data["by_engine"],
            "by_symbol":data.get("by_symbol",[]),"by_engine_symbol":data.get("by_engine_symbol",[]),
            "optimization_gate":{"required_closed_signals_per_engine":settings.min_closed_signals_for_optimization,
              "closed_by_engine":closed_by_engine,"eligible_engines":eligible,
              "candidate_tuning_enabled":False,
              "note":"This gate does not optimize or apply parameters. Any candidate still requires chronological out-of-sample validation and explicit approval."}}

@app.get("/fb",response_class=HTMLResponse)
async def feedback(sid:str=Query(min_length=8,max_length=64),v:str=Query(),sig:str=Query()):
    try: valid=verify(sid,v,sig)
    except Exception: valid=False
    if not valid: raise HTTPException(status_code=403,detail="Invalid feedback signature")
    if runtime["store"] is None: raise HTTPException(status_code=503,detail="Feedback storage unavailable")
    try:
        row=await runtime["store"].save_feedback(sid,v)
    except Exception:
        raise HTTPException(status_code=503,detail="Feedback storage unavailable")
    if not row: raise HTTPException(status_code=404,detail="Signal not found")
    return HTMLResponse("<html><head><meta name='viewport' content='width=device-width'></head>"
      "<body style='font-family:system-ui;text-align:center;padding:48px'>"
      "<h2>Feedback saved</h2><p>Thank you. Your latest feedback is recorded.</p></body></html>")
