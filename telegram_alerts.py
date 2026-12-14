import aiohttp
from config import settings

class Telegram:
    def __init__(self):
        self.session=None
    async def start(self):
        self.session=aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12))
    async def close(self):
        if self.session: await self.session.close()
    async def send(self, payload: dict):
        if not settings.telegram_bot_token or not settings.telegram_chat_id:
            raise RuntimeError("Telegram credentials are not configured")
        url=f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
        sid=payload["signal_id"]
        base=settings.public_base_url.rstrip("/")
        # Signed feedback links are attached by the app's feedback signer.
        from feedback import feedback_url
        buttons=[]
        if settings.tradingview_exchange_prefix.strip():
            chart_symbol=payload["symbol"].replace("B-","").replace("_","")
            buttons.append([{"text":"TradingView chart","url":f"https://www.tradingview.com/chart/?symbol={settings.tradingview_exchange_prefix.strip()}:{chart_symbol}.P"}])
        buttons.extend([
          [{"text":"Good entry","url":feedback_url(base,sid,"good")},{"text":"Too early","url":feedback_url(base,sid,"early")}],
          [{"text":"Too late","url":feedback_url(base,sid,"late")},{"text":"Bad signal","url":feedback_url(base,sid,"bad")}]
        ])
        text=(f"{payload['direction']} — {payload['symbol']}\nEngine: {payload['engine']}\n"
              f"Entry: {payload['entry']}\nSL: {payload['stop_loss']}\n"
              f"T1: {payload['target_1']}\nT2: {payload['target_2']}\n"
              f"R:R to T1: {payload.get('reward_risk_t1','see signal plan')}\n"
              f"Reason: {payload['reason']}\n")
        if payload.get("taker_delta_flip"):
            delta_direction="bullish" if payload.get("direction")=="LONG" else "bearish"
            text+=f"5m tick-rule volume delta: flipped {delta_direction}\\n"
        if payload.get("hourly_level") is not None:
            text+=f"Nearby {payload.get('hourly_level_type','1h')} level: {payload['hourly_level']} (distance {payload.get('hourly_level_distance_atr',0):.2f} ATR)\\n"
        if payload.get("market_warning"):
            text+=f"⚠️ Market warning: {payload['market_warning']}\\n"
        text+=f"Signal ID: {sid}"
        async with self.session.post(url,json={"chat_id":settings.telegram_chat_id,"text":text,"reply_markup":{"inline_keyboard":buttons}}) as resp:
            data=await resp.json()
            if resp.status>=300 or not data.get("ok"): raise RuntimeError(f"Telegram send failed: HTTP {resp.status} {data}")

    async def send_status(self, text: str):
        if not settings.telegram_bot_token or not settings.telegram_chat_id:
            raise RuntimeError("Telegram credentials are not configured")
        url=f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
        async with self.session.post(url,json={"chat_id":settings.telegram_chat_id,"text":text}) as resp:
            data=await resp.json()
            if resp.status>=300 or not data.get("ok"):
                raise RuntimeError(f"Telegram status alert failed: HTTP {resp.status} {data}")
