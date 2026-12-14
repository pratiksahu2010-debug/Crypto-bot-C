from scripts.freeze_universe import extract_instrument_info, extract_price_map

def test_current_prices_direct_instrument_map_is_supported():
    payload={"B-BTC_USDT":{"v":1000,"ls":50000},"B-ETH_USDT":{"v":2000,"ls":3000}}
    assert extract_price_map(payload)["B-BTC_USDT"]["v"]==1000

def test_current_prices_nested_prices_map_is_supported():
    payload={"prices":{"B-BTC_USDT":{"v":1000,"ls":50000}}}
    assert "B-BTC_USDT" in extract_price_map(payload)

def test_current_prices_data_wrapped_map_is_supported():
    payload={"data":{"B-BTC_USDT":{"v":1000,"ls":50000}}}
    assert "B-BTC_USDT" in extract_price_map(payload)

def test_instrument_details_direct_and_wrapped_shapes_are_supported():
    direct={"status":"active","kind":"perpetual","pair":"B-BTC_USDT"}
    assert extract_instrument_info(direct)["status"]=="active"
    wrapped={"instrument":direct}
    assert extract_instrument_info(wrapped)["kind"]=="perpetual"
    nested={"data":{"instrument":direct}}
    assert extract_instrument_info(nested)["pair"]=="B-BTC_USDT"
