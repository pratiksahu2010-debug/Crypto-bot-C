"""One-time universe freezer: ranks active USDT perpetuals by estimated 24h USDT turnover.

Run manually when choosing the initial fixed universe. This script is never run by the service.
"""
import argparse, asyncio, csv
from pathlib import Path
import httpx

ACTIVE="https://api.coindcx.com/exchange/v1/derivatives/futures/data/active_instruments"
PRICES="https://public.coindcx.com/market_data/v3/current_prices/futures/rt"

async def build(limit: int, minimum: float):
    async with httpx.AsyncClient(timeout=30) as client:
        a=await client.get(ACTIVE,params=[("margin_currency_short_name[]","USDT")]); a.raise_for_status()
        p=await client.get(PRICES); p.raise_for_status()
    active=a.json()
    prices=p.json().get("prices",{})
    candidates=[]
    for pair in active if isinstance(active,list) else []:
        item=prices.get(pair,{})
        try:
            volume=float(item.get("v",0))
            last=float(item.get("ls",0))
            quote_turnover=volume*last
        except (TypeError,ValueError):
            continue
        if volume>0 and last>0 and quote_turnover>=minimum:
            candidates.append((pair,quote_turnover,volume,last))
    candidates.sort(key=lambda x:x[1],reverse=True)
    return candidates[:limit]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--limit",type=int,default=100)
    parser.add_argument("--min-quote-volume-usdt",type=float,default=1_000_000.0)
    parser.add_argument("--output",default="universe.txt")
    parser.add_argument("--report",default="universe_liquidity.csv")
    args=parser.parse_args()
    if not 1<=args.limit<=100: raise SystemExit("--limit must be between 1 and 100")
    rows=asyncio.run(build(args.limit,args.min_quote_volume_usdt))
    if not rows: raise SystemExit("No eligible instruments returned; refusing to create an empty or padded universe")
    Path(args.output).write_text("# Frozen CoinDCX USDT futures pairs. Generated once; edit deliberately, never auto-refresh.\n"+"\n".join(x[0] for x in rows)+"\n",encoding="utf-8")
    with open(args.report,"w",newline="",encoding="utf-8") as f:
        w=csv.writer(f); w.writerow(["pair","estimated_24h_quote_turnover_usdt","base_volume","last_price"]); w.writerows(rows)
    print(f"Frozen {len(rows)} instruments to {args.output}; liquidity report: {args.report}")
    if len(rows)<args.limit: print(f"Only {len(rows)} instruments passed; no padding was performed.")

if __name__=="__main__": main()
