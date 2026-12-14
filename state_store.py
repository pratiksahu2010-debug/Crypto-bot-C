import json
import asyncpg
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
                 "target_1":p.target_1,"target_2":p.target_2,"score":r.score,"reason":r.reason}
        async with self.pool.acquire() as c:
            async with c.transaction():
                status=await c.execute("""INSERT INTO signals(signal_id,engine,symbol,direction,candle_time,entry,stop_loss,target_1,target_2,score,reason,diagnostics)
                  VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12::jsonb)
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
