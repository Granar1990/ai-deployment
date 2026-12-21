import json

import pytest

from alto_portfolio.holdings import load_holdings


def test_csv_merges_duplicates(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text("symbol,shares,cost_basis\naapl,10,100\nAAPL,10,200\nMSFT,5,\n\n")
    hs = {h.symbol: h for h in load_holdings(p)}
    assert hs["AAPL"].shares == 20 and hs["AAPL"].cost_basis == 150
    assert hs["MSFT"].cost_basis is None


def test_json(tmp_path):
    p = tmp_path / "h.json"
    p.write_text(json.dumps({"holdings": [{"symbol": "vti", "shares": 3, "cost_basis": 200}]}))
    assert load_holdings(p)[0].symbol == "VTI"


def test_negative_shares_rejected(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text("symbol,shares\nX,-1\n")
    with pytest.raises(ValueError):
        load_holdings(p)
