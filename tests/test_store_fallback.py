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

@pytest.mark.asyncio
async def test_memory_retry_delay_is_scheduled_without_polling():
    store=Store("")
    t=datetime(2025,1,1,tzinfo=timezone.utc)
    await store.save_signal_and_queue("signal-retry",result(t))
    rows=await store.pending_alerts(10)
    await store.mark_failed(rows[0]["id"],"temporary Telegram failure")
    assert await store.pending_alerts(10)==[]
    delay=await store.next_retry_delay()
    assert delay is not None and 8.0<=delay<=10.0

@pytest.mark.asyncio
async def test_outcome_recovery_skips_neon_when_symbol_has_no_open_signals(monkeypatch):
    import pandas as pd
    store=Store("postgresql://not-used")
    called=False
    async def ensure():
        nonlocal called
        called=True
        return False
    monkeypatch.setattr(store,"ensure_connected",ensure)
    frame=pd.DataFrame({"open_time":[datetime(2025,1,1,tzinfo=timezone.utc)],
                        "high":[101.0],"low":[99.0],"close":[100.0]})
    await store.recover_history("B-TEST_USDT",frame)
    assert not called

def test_live_outcome_stop_fill_accounts_for_adverse_open_gaps():
    from state_store import gap_aware_stop_fill
    assert gap_aware_stop_fill(99.0,97.0,"LONG")==97.0
    assert gap_aware_stop_fill(101.0,103.0,"SHORT")==103.0
    assert gap_aware_stop_fill(99.0,100.0,"LONG")==99.0
    assert gap_aware_stop_fill(101.0,100.0,"SHORT")==101.0

@pytest.mark.asyncio
async def test_memory_fallback_deduplicates_repeated_signal_id():
    store=Store("")
    t=datetime(2025,1,1,tzinfo=timezone.utc)
    signal=result(t)
    assert await store.save_signal_and_queue("same-signal",signal) is True
    assert await store.save_signal_and_queue("same-signal",signal) is False
    rows=await store.pending_alerts(10)
    assert len(rows)==1
    assert rows[0]["signal_id"]=="same-signal"

@pytest.mark.asyncio
async def test_feedback_reports_storage_outage_instead_of_unknown_signal():
    store=Store("")
    with pytest.raises(RuntimeError,match="database unavailable"):
        await store.save_feedback("unknown-signal","good")
