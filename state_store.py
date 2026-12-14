import json
import asyncpg
from config import settings
from models import EngineResult

class Store:
    def __init__(self, dsn: str):
        self.dsn=dsn
        self.pool=None
    async def connect(self):
        self.pool=await asyncpg.create_pool(self.dsn,min_size=1,max_size=4,command_timeout=15,ssl="require")
        async with self.pool.acquire() as c:
            await c.execute(open("schema.sql",encoding="utf-8").read())
    async def close(self):
        if self.pool: await self.pool.close()
    async def save_signal_and_queue(self, signal_id: str, r: EngineResult):
        p=r.plan
        if p is None: return False
        payload={"signal_id":signal_id,"engine":r.engine,"symbol":r.symbol,"direction":r.direction,
                 "candle_time":r.candle_time.isoformat(),"entry":p.entry,"stop_loss":p.stop_loss,
                 "target_1":p.target_1,"target_2":p.target_2,"score":r.score,"reason":r.reason,
                 "reward_risk_t1":p.reward_risk_t1}
        async with self.pool.acquire() as c:
            async with c.transaction():
                status=await c.execute("""INSERT INTO signals(signal_id,engine,symbol,direction,candle_time,entry,stop_loss,target_1,target_2,score,reason,diagnostics,current_stop)
                  VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12::jsonb,$7)
                  ON CONFLICT(engine,symbol,direction,candle_time) DO NOTHING""",
                  signal_id,r.engine,r.symbol,r.direction,r.candle_time,p.entry,p.stop_loss,p.target_1,p.target_2,r.score,r.reason,json.dumps(r.diagnostics,default=str))
                if status.endswith(" 0"): return False
                await c.execute("INSERT INTO alert_queue(signal_id,payload) VALUES($1,$2::jsonb)",signal_id,json.dumps(payload))
        return True
    async def pending_alerts(self, limit: int):
        async with self.pool.acquire() as c:
            rows=await c.fetch("""SELECT id,signal_id,payload FROM alert_queue
              WHERE delivered_at IS NULL AND next_attempt_at<=NOW() ORDER BY id DESC LIMIT $1""",limit)
            return [dict(x) for x in rows]
    async def mark_delivered(self, queue_id: int):
        async with self.pool.acquire() as c:
            await c.execute("UPDATE alert_queue SET delivered_at=NOW(),last_error=NULL WHERE id=$1",queue_id)
    async def mark_failed(self, queue_id: int, error: str):
        async with self.pool.acquire() as c:
            await c.execute("""UPDATE alert_queue SET attempts=attempts+1,last_error=$2,
              next_attempt_at=NOW()+LEAST(INTERVAL '15 minutes', INTERVAL '10 seconds' * power(2,LEAST(attempts,6)))
              WHERE id=$1""",queue_id,error[:1000])
    async def save_feedback(self, signal_id: str, value: str):
        async with self.pool.acquire() as c:
            row=await c.fetchrow("SELECT engine,symbol,direction FROM signals WHERE signal_id=$1",signal_id)
            if not row: return None
            await c.execute("""INSERT INTO feedback(signal_id,value) VALUES($1,$2)
              ON CONFLICT(signal_id) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",signal_id,value)
            return row
    async def process_candle(self, symbol: str, candle: dict):
        """Conservatively manage signal outcomes; same-bar stop wins over targets."""
        fee=settings.taker_fee_rate
        slip=settings.slippage_rate
        async with self.pool.acquire() as c:
            rows=await c.fetch("""SELECT * FROM signals WHERE symbol=$1 AND status='OPEN'
              AND (last_processed_candle IS NULL OR last_processed_candle<$2) FOR UPDATE""",symbol,candle["open_time"])
            for row in rows:
                direction=row["direction"]
                entry=float(row["entry"]); stop=float(row["current_stop"] or row["stop_loss"])
                t1=float(row["target_1"]); t2=float(row["target_2"])
                remaining=float(row["remaining_fraction"]); net=float(row["net_return"])
                risk=max(abs(entry-float(row["stop_loss"])),1e-12)
                bars=int(row["bars_held"])+1
                high=float(candle["high"]); low=float(candle["low"]); close=float(candle["close"])
                if direction=="LONG":
                    mfe=max(float(row["mfe_r"]),(high-entry)/risk)
                    mae=max(float(row["mae_r"]),(entry-low)/risk)
                    stop_hit=low<=stop
                    first_target=high>=t1
                    second_target=high>=t2
                    def leg(px,frac): return frac*((px-entry)/entry)-frac*(2*fee+2*slip)
                else:
                    mfe=max(float(row["mfe_r"]),(entry-low)/risk)
                    mae=max(float(row["mae_r"]),(high-entry)/risk)
                    stop_hit=high>=stop
                    first_target=low<=t1
                    second_target=low<=t2
                    def leg(px,frac): return frac*((entry-px)/entry)-frac*(2*fee+2*slip)
                status="OPEN"; exit_price=None; current_stop=stop; t1_hit=bool(row["t1_hit"])
                if not t1_hit:
                    if stop_hit:
                        net+=leg(stop,remaining); remaining=0; status="SL"; exit_price=stop
                    elif first_target:
                        net+=leg(t1,0.5); remaining=0.5; t1_hit=True; current_stop=entry
                        # If T1 and breakeven stop occur in the same candle, assume stop-first for the remainder.
                        be_hit=(low<=entry) if direction=="LONG" else (high>=entry)
                        if be_hit:
                            net+=leg(entry,remaining); remaining=0; status="T1_BE"; exit_price=entry
                        elif second_target:
                            net+=leg(t2,remaining); remaining=0; status="T2"; exit_price=t2
                        elif bars>=8:
                            net+=leg(close,remaining); remaining=0; status="TIME"; exit_price=close
                    elif bars>=8:
                        net+=leg(close,remaining); remaining=0; status="TIME"; exit_price=close
                else:
                    be_hit=(low<=current_stop) if direction=="LONG" else (high>=current_stop)
                    if be_hit:
                        net+=leg(current_stop,remaining); remaining=0; status="T1_BE"; exit_price=current_stop
                    elif second_target:
                        net+=leg(t2,remaining); remaining=0; status="T2"; exit_price=t2
                    elif bars>=8:
                        net+=leg(close,remaining); remaining=0; status="TIME"; exit_price=close
                closed=status!="OPEN"
                await c.execute("""UPDATE signals SET mfe_r=$2,mae_r=$3,bars_held=$4,t1_hit=$5,
                  remaining_fraction=$6,current_stop=$7,net_return=$8,exit_price=$9,status=$10,
                  closed_at=CASE WHEN $11 THEN NOW() ELSE closed_at END,last_processed_candle=$12
                  WHERE signal_id=$1""",row["signal_id"],mfe,mae,bars,t1_hit,remaining,current_stop,net,exit_price,status,closed,candle["open_time"])
    async def stats(self):
        async with self.pool.acquire() as c:
            overall=await c.fetchrow("""SELECT COUNT(*) total,
              COUNT(*) FILTER(WHERE status IN ('T2','T1_BE') AND net_return>0) wins,
              AVG(net_return) FILTER(WHERE status<>'OPEN') expectancy,
              SUM(net_return) FILTER(WHERE net_return>0) gains,
              ABS(SUM(net_return) FILTER(WHERE net_return<0)) losses
              FROM signals""")
            by_engine=await c.fetch("""SELECT engine,COUNT(*) total,AVG(net_return) FILTER(WHERE status<>'OPEN') expectancy,
              COUNT(*) FILTER(WHERE status<>'OPEN') closed FROM signals GROUP BY engine ORDER BY engine""")
            return {"overall":dict(overall),"by_engine":[dict(x) for x in by_engine]}
