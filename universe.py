import httpx
from config import settings

ACTIVE_URL="https://api.coindcx.com/exchange/v1/derivatives/futures/data/active_instruments"
async def validate_universe() -> list[str]:
    symbols=settings.symbols
    if not symbols: raise RuntimeError("UNIVERSE_SYMBOLS must contain a fixed, explicit symbol list")
    params=[("margin_currency_short_name[]","USDT")]
    async with httpx.AsyncClient(timeout=20) as client:
        response=await client.get(ACTIVE_URL,params=params)
        response.raise_for_status()
        data=response.json()
    active=set()
    for item in data if isinstance(data,list) else data.get("data",[]):
        if isinstance(item,str): active.add(item.upper())
        elif isinstance(item,dict):
            pair=item.get("pair") or item.get("instrument")
            if pair: active.add(str(pair).upper())
    missing=sorted(set(symbols)-active)
    if missing: raise RuntimeError(f"Configured instruments not active on CoinDCX: {missing}")
    return symbols
