from models import TradePlan

def build_plan(direction: str, entry: float, sweep_extreme: float, atr_value: float,
               range_low: float, range_high: float, max_stop_atr: float = 1.5,
               min_rr: float = 1.5) -> TradePlan | None:
    """Build a plan only when the objective range midpoint is on the profitable side."""
    if direction not in {"LONG", "SHORT"} or atr_value <= 0 or range_high <= range_low:
        return None
    buffer = 0.1 * atr_value
    midpoint = (range_low + range_high) / 2.0
    if direction == "LONG":
        stop = sweep_extreme - buffer
        t1, t2 = midpoint, range_high
        risk, reward = entry - stop, midpoint - entry
    else:
        stop = sweep_extreme + buffer
        t1, t2 = midpoint, range_low
        risk, reward = stop - entry, entry - midpoint
    if risk <= 0 or risk > max_stop_atr * atr_value or reward <= 0:
        return None
    if direction == "LONG" and not (entry < t1 < t2):
        return None
    if direction == "SHORT" and not (entry > t1 > t2):
        return None
    rr = reward / risk
    if rr < min_rr:
        return None
    return TradePlan(entry, stop, t1, t2, risk, rr)
