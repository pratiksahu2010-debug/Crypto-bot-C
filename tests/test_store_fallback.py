from datetime import datetime, timedelta, timezone
import pytest
from models import EngineResult, TradePlan
from state_store import Store

def result(at):
    plan=TradePlan(100,99,102,104,1,2.0)
    return EngineResult("C1","B-TEST_USDT","LONG",at,"test setup",7.0,plan,{})

@pytest.mark.asyncio
async def test_neon_unavailable_still_buffers_and_delivers_newest_first():
    store=Store("")
    t=datetime(2025,1,1,tzinfo=timezone.utc)
    assert await store.save_signal_and_queue("signal-old",result(t))
    assert await store.save_signal_and_queue("signal-new",result(t+timedelta(minutes=5)))
    rows=await store.pending_alerts(10)
    assert [x["signal_id"] for x in rows]==["signal-new","signal-old"]
    await store.mark_delivered(rows[0]["id"],rows[0]["signal_id"])
    rows=await store.pending_alerts(10)
    assert [x["signal_id"] for x in rows]==["signal-old"]
