"""One-time universe freezer; not invoked by the running service.
The branch workflow commits the frozen list only on an explicit source/workflow change.
"""
import argparse, asyncio, csv
from pathlib import Path
import httpx

ACTIVE="https://api.coindcx.com/exchange/v1/derivatives/futures/data/active_instruments"
PRICES="https://public.coindcx.com/market_data/v3/current_prices/futures/rt"
INSTRUMENT="https://api.coindcx.com/exchange/v1/derivatives/futures/data/instrument"

def extract_price_map(payload):
    prices=payload.get("prices") if isinstance(payload,dict) else None
    if not isinstance(prices,dict):
        prices=payload.get("data",payload) if isinstance(payload,dict) else None
    if isinstance(prices,dict) and isinstance(prices.get("prices"),dict):
        prices=prices["prices"]
    if not isinstance(prices,dict):
        raise ValueError("CoinDCX current-prices response did not contain an instrument map")
    return prices

def extract_instrument_info(payload):
    info=payload
    while isinstance(info,dict):
        nested=next((info[key] for key in ("instrument","data")
                     if isinstance(info.get(key),dict)),None)
        if nested is None: break
        info=nested
    return info if isinstance(info,dict) else {}

async def build(limit: int, minimum: float):
    async with httpx.AsyncClient(timeout=30) as client:
        a=await client.get(ACTIVE,params=[("margin_currency_short_name[]","USDT")]); a.raise_for_status()
        p=await client.get(PRICES); p.raise_for_status()
        active=a.json()
        prices=extract_price_map(p.json())
        sem=asyncio.Semaphore(10)
        async def valid_perpetual(pair):
            async with sem:
                try:
                    r=await client.get(INSTRUMENT,params={"pair":pair,"margin_currency_short_name":"USDT"})
                    r.raise_for_status()
                    info=extract_instrument_info(r.json())
                    return (info.get("status")=="active" and info.get("kind")=="perpetual"
                        and info.get("margin_currency_short_name")=="USDT"
                        and info.get("exit_only") is False and info.get("pair")==pair)
                except Exception:
                    return False
        candidates=[]
        if not isinstance(active,list):
            raise RuntimeError("CoinDCX active-instruments response was not a list")
        for pair in active:
            item=prices.get(pair,{})
            if not isinstance(item,dict): continue
            try:
                volume=float(item.get("v",0)); last=float(item.get("ls",0))
                # Rank on CoinDCX's exchange-reported 24h volume field directly.
                # Its unit is not stated in the public ticker schema; do not multiply by price
                # or claim that this is USDT quote turnover.
                reported_volume_field=volume
            except (TypeError,ValueError):
                continue
            if reported_volume_field>0 and last>0 and reported_volume_field>=minimum:
                candidates.append((pair,reported_volume_field,volume,last))
        eligible=await asyncio.gather(*(valid_perpetual(x[0]) for x in candidates))
        candidates=[row for row,ok in zip(candidates,eligible) if ok]
    candidates.sort(key=lambda x:x[1],reverse=True)
    return candidates[:limit]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--limit",type=int,default=100)
    parser.add_argument("--min-volume-field","--min-volume-notional-usdt",dest="min_volume_field",type=float,default=1_000_000.0)
    parser.add_argument("--output",default="universe.txt")
    parser.add_argument("--report",default="universe_liquidity.csv")
    args=parser.parse_args()
    if not 1<=args.limit<=100: raise SystemExit("--limit must be between 1 and 100")
    rows=asyncio.run(build(args.limit,args.min_volume_field))
    if not rows: raise SystemExit("No eligible active USDT perpetuals passed the reported 24h volume-field floor; refusing to create an empty or padded universe")
    Path(args.output).write_text("# Frozen active USDT perpetual pairs. Generated once; never auto-refresh.\n"+"\n".join(x[0] for x in rows)+"\n",encoding="utf-8")
    with open(args.report,"w",newline="",encoding="utf-8") as f:
        w=csv.writer(f); w.writerow(["pair","reported_24h_volume_field","api_v_24h_volume_field","last_price"]); w.writerows(rows)
    print(f"Frozen {len(rows)} active USDT perpetuals to {args.output}; audit report: {args.report}")
    if len(rows)<args.limit: print(f"Only {len(rows)} instruments passed; no padding was performed.")

if __name__=="__main__": main()
