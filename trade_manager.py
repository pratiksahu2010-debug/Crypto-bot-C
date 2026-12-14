from models import TradePlan

def build_plan(direction: str, entry: float, sweep_extreme: float, atr_value: float,
               range_low: float, range_high: float, max_stop_atr: float = 1.5,
               min_rr: float = 1.5) -> TradePlan | None:
    if direction not in {"LONG", "SHORT"} or atr_value <= 0 or range_high <= range_low:
        return None
    buffer = 0.1 * atr_value
    if direction == "LONG":
        stop = sweep_extreme - buffer
        t1 = (entry + range_high) / 2
        t2 = range_high
        risk = entry - stop
        reward = t1 - entry
    else:
        stop = sweep_extreme + buffer
        t1 = (entry + range_low) / 2
        t2 = range_low
        risk = stop - entry
        reward = entry - t1
    if risk <= 0 or risk > max_stop_atr * atr_value or reward <= 0:
        return None
    rr = reward / risk
    if rr < min_rr:
        return None
    return TradePlan(entry, stop, t1, t2, risk, rr)
