import pytest
from scripts import freeze_universe


def test_extract_price_map_supports_direct_and_wrapped_payloads():
    assert freeze_universe.extract_price_map({"B-BTC_USDT":{"v":10}})=={"B-BTC_USDT":{"v":10}}
    assert freeze_universe.extract_price_map({"data":{"prices":{"B-ETH_USDT":{"v":20}}}})=={"B-ETH_USDT":{"v":20}}


def test_extract_instrument_info_unwraps_nested_coin_dcx_response():
    payload={"data":{"instrument":{"pair":"B-BTC_USDT","kind":"perpetual"}}}
    assert freeze_universe.extract_instrument_info(payload)["pair"]=="B-BTC_USDT"


@pytest.mark.asyncio
async def test_freezer_ranks_reported_volume_field_without_price_multiplication(monkeypatch):
    class Response:
        def __init__(self,payload): self.payload=payload
        def raise_for_status(self): pass
        def json(self): return self.payload

    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self,*args): return None
        async def get(self,url,params=None):
            if url==freeze_universe.ACTIVE:
                return Response(["B-A_USDT","B-B_USDT","B-C_USDT"])
            if url==freeze_universe.PRICES:
                return Response({"prices":{
                    "B-A_USDT":{"v":1000,"ls":0.1},
                    "B-B_USDT":{"v":900,"ls":10},
                    "B-C_USDT":{"v":800,"ls":100}
                }})
            pair=params["pair"]
            return Response({"instrument":{"status":"active","kind":"perpetual",
                "margin_currency_short_name":"USDT","exit_only":False,"pair":pair}})

    monkeypatch.setattr(freeze_universe.httpx,"AsyncClient",lambda **kwargs:FakeClient())
    rows=await freeze_universe.build(2,0)
    assert [x[0] for x in rows]==["B-A_USDT","B-B_USDT"]
    assert rows[0][1]==1000
