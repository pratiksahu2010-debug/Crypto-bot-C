from pathlib import Path
import httpx
from config import settings

ACTIVE_URL="https://api.coindcx.com/exchange/v1/derivatives/futures/data/active_instruments"
def _read_frozen_file():
    path=Path("universe.txt")
    if not path.exists(): return []
    values=[]
    for line in path.read_text(encoding="utf-8").splitlines():
        line=line.split("#",1)[0].strip()
        if line: values.extend(x.strip().upper() for x in line.split(",") if x.strip())
    return values

async def validate_universe() -> list[str]:
    symbols=settings.symbols or _read_frozen_file()
    if not symbols: raise RuntimeError("Set UNIVERSE_SYMBOLS or create a frozen universe.txt; no automatic universe selection occurs at runtime")
    if len(symbols)>settings.max_universe_size: raise RuntimeError(f"Frozen universe has {len(symbols)} symbols; max is {settings.max_universe_size}")
    if len(symbols)!=len(set(symbols)): raise RuntimeError("Frozen universe contains duplicate instruments")
    async with httpx.AsyncClient(timeout=20) as client:
        response=await client.get(ACTIVE_URL,params=[("margin_currency_short_name[]","USDT")])
        response.raise_for_status()
        data=response.json()
    active={str(x).upper() for x in data if isinstance(x,str)} if isinstance(data,list) else set()
    missing=sorted(set(symbols)-active)
    if missing: raise RuntimeError(f"Configured instruments not active USDT futures on CoinDCX: {missing}")
    return symbols
