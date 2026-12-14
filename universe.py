from pathlib import Path
import asyncio
import httpx
from config import settings

ACTIVE_URL="https://api.coindcx.com/exchange/v1/derivatives/futures/data/active_instruments"
INSTRUMENT_URL="https://api.coindcx.com/exchange/v1/derivatives/futures/data/instrument"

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
        active={str(x).upper() for x in response.json() if isinstance(x,str)}
        missing=sorted(set(symbols)-active)
        if missing: raise RuntimeError(f"Configured instruments not active USDT futures on CoinDCX: {missing}")
        sem=asyncio.Semaphore(10)
        async def verify_perpetual(pair):
            async with sem:
                r=await client.get(INSTRUMENT_URL,params={"pair":pair,"margin_currency_short_name":"USDT"})
                r.raise_for_status()
                payload=r.json()
                info=payload
                while isinstance(info,dict):
                    nested=next((info[key] for key in ("instrument","data")
                                 if isinstance(info.get(key),dict)),None)
                    if nested is None: break
                    info=nested
                return (info.get("status")=="active" and info.get("kind")=="perpetual"
                        and info.get("margin_currency_short_name")=="USDT"
                        and info.get("exit_only") is False and info.get("pair")==pair)
        checks=await asyncio.gather(*(verify_perpetual(pair) for pair in symbols),return_exceptions=True)
    invalid=[pair for pair,ok in zip(symbols,checks) if ok is not True]
    if invalid: raise RuntimeError(f"Configured symbols are not active USDT perpetuals or could not be verified: {invalid}")
    return symbols
