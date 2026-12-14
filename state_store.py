import json, logging, time
from datetime import datetime, timedelta
import asyncpg
from config import settings
from models import EngineResult

log=logging.getLogger(__name__)

def gap_aware_stop_fill(stop: float, open_price: float, direction: str) -> float:
    if direction=="LONG" and open_price<stop: return open_price
    if direction=="SHORT" and open_price>stop: return open_price
    return stop

class Store:
    """Neon-first store with volatile in-process fallback while Neon is unreachable."""
    def __init__(self, dsn: str):
        self.dsn=dsn
        self.pool=None
        self.memory_signals={}
        self.memory_queue={}
        self.memory_delivered=set()
        self.open_signal_symbols=set()
        self.retry_after=0.0
    async def connect(self):
        await self.ensure_connected()
    async def ensure_connected(self):
        if self.pool: return True
        if not self.dsn: return False
        now=time.monotonic()
        if now<self.retry_after: return False
        self.retry_after=now+10.0
        pool=None
        try:
            pool=await asyncpg.create_pool(self.dsn,min_size=0,max_size=3,max_inactive_connection_lifetime=30,command_timeout=15,ssl="require")
            async with pool.acquire() as c:
                await c.execute(open("schema.sql",encoding="utf-8").read())
            self.pool=pool
            await self._flush_memory()
            async with self.pool.acquire() as c:
                rows=await c.fetch("SELECT DISTINCT symbol FROM signals WHERE status='OPEN'")
            self.open_signal_symbols={row["symbol"] for row in rows}
            self.retry_after=0.0
            log.info("Neon PostgreSQL connected")
            return True
        except Exception as exc:
            if pool:
                try: await pool.close()
                except Exception: pass
            self.pool=None
            log.warning("Neon unavailable; using volatile in-memory signal/alert buffer: %s",exc)
            return False
    async def _flush_memory(self):
        if not self.pool: return
        async with self.pool.acquire() as c:
            async with c.transaction():
                for sid,p in list(self.memory_signals.items()):
                    await c.execute("""INSERT INTO signals(signal_id,engine,symbol,direction,candle_time,entry,stop_loss,target_1,target_2,score,time_stop_candles,reason,diagnostics,current_stop)
                      VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13::jsonb,$7)
                      ON CONFLICT(engine,symbol,direction,candle_time) DO NOTHING""",
                      sid,p["engine"],p["symbol"],p["direction"],datetime.fromisoformat(p["candle_time"]),p["entry"],p["stop_loss"],p["target_1"],p["target_2"],p["score"],p["time_stop_candles"],p["reason"],json.dumps(p.get("diagnostics",{}),default=str))
                for sid,q in list(self.memory_queue.items()):
                    delivered_at="NOW()" if q["delivered"] or sid in self.memory_delivered else "NULL"
                    await c.execute(f"""INSERT INTO alert_queue(signal_id,payload,attempts,delivered_at,last_error)
                      VALUES($1,$2::jsonb,$3,{delivered_at},$4)
                      ON CONFLICT(signal_id) DO UPDATE SET delivered_at=COALESCE(alert_queue.delivered_at,EXCLUDED.delivered_at)""",
                      sid,json.dumps(q["payload"]),q["attempts"],q.get("last_error"))
                for sid in list(self.memory_delivered):
                    await c.execute("UPDATE alert_queue SET delivered_at=COALESCE(delivered_at,NOW()) WHERE signal_id=$1",sid)
        self.memory_signals.clear()
        self.memory_queue.clear()
        self.memory_delivered.clear()
    async def close(self):
        if self.pool: await self.pool.close()
    async def save_signal_and_queue(self, signal_id: str, r: EngineResult):
        p=r.plan
        if p is None: return False
        payload={"signal_id":signal_id,"engine":r.engine,"symbol":r.symbol,"direction":r.direction,
                 "candle_time":r.candle_time.isoformat(),"entry":p.entry,"stop_loss":p.stop_loss,
                 "target_1":p.target_1,"target_2":p.target_2,"score":r.score,"reason":r.reason,
                 "reward_risk_t1":p.reward_risk_t1,"time_stop_candles":p.time_stop_candles}
        for key in ("taker_delta_flip","taker_delta","previous_taker_delta","hourly_level",
                    "hourly_level_type","hourly_level_hour_utc","hourly_level_distance_atr","market_warning","btc_context","taker_delta_method"):
            if key in r.diagnostics: payload[key]=r.diagnostics[key]
        record={**payload,"diagnostics":r.diagnostics}
        if await self.ensure_connected():
            try:
                async with self.pool.acquire() as c:
                    async with c.transaction():
                        status=await c.execute("""INSERT INTO signals(signal_id,engine,symbol,direction,candle_time,entry,stop_loss,target_1,target_2,score,time_stop_candles,reason,diagnostics,current_stop)
                          VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13::jsonb,$7)
                          ON CONFLICT(engine,symbol,direction,candle_time) DO NOTHING""",
                          signal_id,r.engine,r.symbol,r.direction,r.candle_time,p.entry,p.stop_loss,p.target_1,p.target_2,r.score,p.time_stop_candles,r.reason,json.dumps(r.diagnostics,default=str))
                        if status.endswith(" 0"): return False
                        await c.execute("INSERT INTO alert_queue(signal_id,payload) VALUES($1,$2::jsonb) ON CONFLICT(signal_id) DO NOTHING",signal_id,json.dumps(payload))
                self.open_signal_symbols.add(r.symbol)
                return True
            except Exception as exc:
                log.exception("Neon write failed; buffering signal in memory: %s",exc)
                self.pool=None
                self.retry_after=time.monotonic()+10.0
        if signal_id in self.memory_signals: return False
        self.memory_signals[signal_id]=record
        self.open_signal_symbols.add(r.symbol)
        self.memory_queue[signal_id]={"payload":payload,"attempts":0,"next_attempt":0.0,"created_at":time.monotonic(),"delivered":False,"last_error":None}
        return True
    async def pending_alerts(self, limit: int):
        if await self.ensure_connected():
            try:
                async with self.pool.acquire() as c:
                    rows=await c.fetch("""SELECT id,signal_id,payload FROM alert_queue
                      WHERE delivered_at IS NULL AND next_attempt_at<=NOW() ORDER BY id DESC LIMIT $1""",limit)
                    return [dict(x) for x in rows]
            except Exception as exc:
                log.warning("Neon queue read failed; falling back to memory queue: %s",exc)
                self.pool=None
                self.retry_after=time.monotonic()+10.0
        now=time.monotonic()
        pending=[(sid,q) for sid,q in self.memory_queue.items() if not q["delivered"] and q["next_attempt"]<=now]
        pending.sort(key=lambda item:item[1].get("created_at",0.0),reverse=True)
        return [{"id":"mem:"+sid,"signal_id":sid,"payload":q["payload"]} for sid,q in pending[:limit]]

    async def next_retry_delay(self):
        """Return seconds until the next durable/volatile retry; None means no queued work."""
        now=time.monotonic()
        memory=[max(0.0,q["next_attempt"]-now) for q in self.memory_queue.values() if not q["delivered"]]
        if self.pool:
            try:
                async with self.pool.acquire() as c:
                    delay=await c.fetchval("""SELECT EXTRACT(EPOCH FROM (MIN(next_attempt_at)-NOW()))
                      FROM alert_queue WHERE delivered_at IS NULL""")
                if delay is None:
                    return min(memory) if memory else None
                values=[max(0.0,float(delay))]+memory
                return min(values)
            except Exception as exc:
                log.warning("Could not inspect next durable alert retry: %s",exc)
                self.pool=None
                self.retry_after=time.monotonic()+10.0
        if memory: return min(min(memory),60.0)
        return 60.0

    async def mark_delivered(self, queue_id, signal_id=None):
        if str(queue_id).startswith("mem:"):
            sid=str(queue_id)[4:]
            if sid in self.memory_queue: self.memory_queue[sid]["delivered"]=True
            return
        if self.pool:
            try:
                async with self.pool.acquire() as c:
                    await c.execute("UPDATE alert_queue SET delivered_at=NOW(),last_error=NULL WHERE id=$1",int(queue_id))
                return
            except Exception as exc:
                log.warning("Could not persist delivery mark; retaining it in memory: %s",exc)
                self.pool=None
                self.retry_after=time.monotonic()+10.0
                if signal_id: self.memory_delivered.add(signal_id)
    async def mark_failed(self, queue_id, error: str):
        if str(queue_id).startswith("mem:"):
            sid=str(queue_id)[4:]
            if sid in self.memory_queue:
                q=self.memory_queue[sid]; q["attempts"]+=1; q["last_error"]=error[:1000]
                q["next_attempt"]=time.monotonic()+min(900,settings.alert_retry_seconds*(2**min(max(0,q["attempts"]-1),6)))
            return
        if self.pool:
            try:
                async with self.pool.acquire() as c:
                    await c.execute("""UPDATE alert_queue SET attempts=attempts+1,last_error=$2,
                      next_attempt_at=NOW()+(LEAST(900,$3 * power(2,LEAST(attempts,6))) * INTERVAL '1 second')
                      WHERE id=$1""",int(queue_id),error[:1000],settings.alert_retry_seconds)
            except Exception as exc:
                log.warning("Could not persist retry schedule: %s",exc)
                self.pool=None
                self.retry_after=time.monotonic()+10.0
    async def save_feedback(self, signal_id: str, value: str):
        if not await self.ensure_connected(): raise RuntimeError("Neon database unavailable; feedback was not saved")
        async with self.pool.acquire() as c:
            row=await c.fetchrow("SELECT engine,symbol,direction FROM signals WHERE signal_id=$1",signal_id)
            if not row: return None
            await c.execute("""INSERT INTO feedback(signal_id,value) VALUES($1,$2)
              ON CONFLICT(signal_id) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",signal_id,value)
            return row
    async def process_candle(self, symbol: str, candle: dict):
        if not await self.ensure_connected(): return
        fee=settings.taker_fee_rate; slip=settings.slippage_rate
        async with self.pool.acquire() as c:
            async with c.transaction():
                rows=await c.fetch("""SELECT * FROM signals WHERE symbol=$1 AND status='OPEN'
                  AND candle_time<$2
                  AND (last_processed_candle IS NULL OR last_processed_candle<$2) FOR UPDATE""",symbol,candle["open_time"])
                for row in rows:
                    direction=row["direction"]
                    entry=float(row["entry"]); stop=float(row["current_stop"] or row["stop_loss"])
                    t1=float(row["target_1"]); t2=float(row["target_2"])
                    time_stop=int(row["time_stop_candles"] or settings.time_stop_candles)
                    remaining=float(row["remaining_fraction"]); net=float(row["net_return"])
                    risk=max(abs(entry-float(row["stop_loss"])),1e-12)
                    bars=int(row["bars_held"])+1
                    high=float(candle["high"]); low=float(candle["low"]); close=float(candle["close"])
                    open_price=float(candle.get("open",close))
                    if direction=="LONG":
                        mfe=max(float(row["mfe_r"]),(high-entry)/risk); mae=max(float(row["mae_r"]),(entry-low)/risk)
                        stop_hit=low<=stop; first_target=high>=t1; second_target=high>=t2
                        def leg(px,frac): return frac*((px-entry)/entry)-frac*(2*fee+2*slip)
                    else:
                        mfe=max(float(row["mfe_r"]),(entry-low)/risk); mae=max(float(row["mae_r"]),(high-entry)/risk)
                        stop_hit=high>=stop; first_target=low<=t1; second_target=low<=t2
                        def leg(px,frac): return frac*((entry-px)/entry)-frac*(2*fee+2*slip)
                    status="OPEN"; exit_price=None; current_stop=stop; t1_hit=bool(row["t1_hit"])
                    if not t1_hit:
                        if stop_hit:
                            exit_price=gap_aware_stop_fill(stop,open_price,direction)
                            net+=leg(exit_price,remaining); remaining=0; status="SL"
                        elif first_target:
                            net+=leg(t1,0.5); remaining=0.5; t1_hit=True; current_stop=entry
                            be_hit=(low<=entry) if direction=="LONG" else (high>=entry)
                            if be_hit:
                                exit_price=gap_aware_stop_fill(entry,open_price,direction)
                                net+=leg(exit_price,remaining); remaining=0; status="T1_BE"
                            elif second_target:
                                net+=leg(t2,remaining); remaining=0; status="T2"; exit_price=t2
                            elif bars>=time_stop:
                                net+=leg(close,remaining); remaining=0; status="TIME"; exit_price=close
                        elif bars>=time_stop:
                            net+=leg(close,remaining); remaining=0; status="TIME"; exit_price=close
                    else:
                        be_hit=(low<=current_stop) if direction=="LONG" else (high>=current_stop)
                        if be_hit:
                            exit_price=gap_aware_stop_fill(current_stop,open_price,direction)
                            net+=leg(exit_price,remaining); remaining=0; status="T1_BE"
                        elif second_target:
                            net+=leg(t2,remaining); remaining=0; status="T2"; exit_price=t2
                        elif bars>=time_stop:
                            net+=leg(close,remaining); remaining=0; status="TIME"; exit_price=close
                    closed=status!="OPEN"
                    await c.execute("""UPDATE signals SET mfe_r=$2,mae_r=$3,bars_held=$4,t1_hit=$5,
                      remaining_fraction=$6,current_stop=$7,net_return=$8,exit_price=$9,status=$10,
                      closed_at=CASE WHEN $11 THEN NOW() ELSE closed_at END,last_processed_candle=$12
                      WHERE signal_id=$1""",row["signal_id"],mfe,mae,bars,t1_hit,remaining,current_stop,net,exit_price,status,closed,candle["open_time"])
                return len(rows)
    async def mark_data_gap(self, symbol: str, gap_end):
        if not await self.ensure_connected(): return 0
        async with self.pool.acquire() as c:
            status=await c.execute("""UPDATE signals SET status='DATA_GAP',closed_at=NOW(),
              remaining_fraction=0,last_processed_candle=$2
              WHERE symbol=$1 AND status='OPEN' AND candle_time<$2
              AND (last_processed_candle IS NULL OR last_processed_candle<$2)""",symbol,gap_end)
        return int(status.split()[-1])

    async def recover_history(self, symbol: str, frame):
        if symbol not in self.open_signal_symbols: return
        if not await self.ensure_connected(): return
        async with self.pool.acquire() as c:
            first=await c.fetchval("SELECT MIN(COALESCE(last_processed_candle,candle_time)) FROM signals WHERE symbol=$1 AND status='OPEN'",symbol)
        if first is None:
            self.open_signal_symbols.discard(symbol)
            return
        frame_start=frame.open_time.iloc[0]
        frame_start=frame_start.to_pydatetime() if hasattr(frame_start,"to_pydatetime") else frame_start
        if first<frame_start:
            await self.mark_data_gap(symbol,frame_start)
            async with self.pool.acquire() as c:
                first=await c.fetchval("SELECT MIN(COALESCE(last_processed_candle,candle_time)) FROM signals WHERE symbol=$1 AND status='OPEN'",symbol)
            if first is None:
                self.open_signal_symbols.discard(symbol)
                return
        previous=None
        for row in frame.itertuples(index=False):
            open_time=row.open_time.to_pydatetime() if hasattr(row.open_time,"to_pydatetime") else row.open_time
            if previous is not None and open_time-previous!=timedelta(minutes=5):
                await self.mark_data_gap(symbol,open_time)
                async with self.pool.acquire() as c:
                    first=await c.fetchval("SELECT MIN(COALESCE(last_processed_candle,candle_time)) FROM signals WHERE symbol=$1 AND status='OPEN'",symbol)
            previous=open_time
            if first is None:
                self.open_signal_symbols.discard(symbol)
                break
            if open_time<=first: continue
            candle={"open_time":open_time,"open":float(row.open),"high":float(row.high),"low":float(row.low),"close":float(row.close)}
            await self.process_candle(symbol,candle)
            async with self.pool.acquire() as c:
                first=await c.fetchval("SELECT MIN(COALESCE(last_processed_candle,candle_time)) FROM signals WHERE symbol=$1 AND status='OPEN'",symbol)
    async def stats(self):
        if not await self.ensure_connected():
            return {"overall":{},"by_engine":[],"by_symbol":[],"database":"unavailable"}
        async with self.pool.acquire() as c:
            overall=await c.fetchrow("""SELECT COUNT(*) total,
              COUNT(*) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP')) closed,
              COUNT(*) FILTER(WHERE status='DATA_GAP') data_gap_unknown,
              COUNT(*) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return>0) wins,
              AVG(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP')) expectancy,
              AVG(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return>0) average_win,
              AVG(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return<0) average_loss,
              SUM(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return>0) gains,
              ABS(SUM(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return<0)) losses,
              AVG(mfe_r) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP')) avg_mfe_r,
              AVG(mae_r) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP')) avg_mae_r
              FROM signals""")
            by_engine=await c.fetch("""SELECT engine,COUNT(*) total,
              AVG(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP')) expectancy,
              COUNT(*) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP')) closed,
              COUNT(*) FILTER(WHERE status='DATA_GAP') data_gap_unknown,
              COUNT(*) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return>0) wins,
              AVG(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return>0) average_win,
              AVG(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return<0) average_loss,
              SUM(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return>0) gains,
              ABS(SUM(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return<0)) losses
              FROM signals GROUP BY engine ORDER BY engine""")
            by_symbol=await c.fetch("""SELECT symbol,COUNT(*) total,
              AVG(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP')) expectancy,
              COUNT(*) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP')) closed,
              COUNT(*) FILTER(WHERE status='DATA_GAP') data_gap_unknown,
              COUNT(*) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return>0) wins,
              AVG(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return>0) average_win,
              AVG(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return<0) average_loss,
              SUM(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return>0) gains,
              ABS(SUM(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return<0)) losses
              FROM signals GROUP BY symbol ORDER BY symbol""")
            by_engine_symbol=await c.fetch("""SELECT engine,symbol,COUNT(*) total,
              AVG(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP')) expectancy,
              COUNT(*) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP')) closed,
              COUNT(*) FILTER(WHERE status='DATA_GAP') data_gap_unknown,
              COUNT(*) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return>0) wins,
              AVG(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return>0) average_win,
              AVG(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return<0) average_loss,
              SUM(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return>0) gains,
              ABS(SUM(net_return) FILTER(WHERE status NOT IN ('OPEN','DATA_GAP') AND net_return<0)) losses
              FROM signals GROUP BY engine,symbol ORDER BY engine,symbol""")
            def enrich(record):
                item=dict(record)
                closed=int(item.get("closed") or 0)
                wins=int(item.get("wins") or 0)
                gains=float(item["gains"] or 0.0)
                losses=float(item["losses"] or 0.0)
                item["win_rate"]=wins/closed if closed else 0.0
                item["profit_factor"]=gains/losses if losses else None
                return item
            data=enrich(overall)
            return {"overall":data,"by_engine":[enrich(x) for x in by_engine],
                    "by_symbol":[enrich(x) for x in by_symbol],
                    "by_engine_symbol":[enrich(x) for x in by_engine_symbol],"database":"connected"}
