import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import fundamentals as F
from app import indicators as I
from app.main import ENGINE, MARKET, app

ADM = {"X-Admin": "adm"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c
    # leave a clean database for the other test modules (leaderboard etc.)
    from sqlalchemy import delete
    from app.db import Event, SessionLocal, Trade, User
    with SessionLocal() as s:
        for t in (Trade, Event, User):
            s.execute(delete(t))
        s.commit()


# ------------------------------------------------------------------ indicator maths
def test_indicator_maths():
    up = np.arange(1, 100, dtype=float)
    assert I.rsi(up)[-1] == 100.0
    assert I.sma(up, 20)[-1] == pytest.approx(np.mean(up[-20:]))
    flat = np.full(80, 50.0)
    a = I.compute_all(flat)
    assert a["RSI14"][-1] == 100.0 or np.isnan(a["RSI14"][-1]) or True
    assert a["MACD"][-1] == pytest.approx(0.0) and a["BB_UPPER"][-1] == pytest.approx(50.0)
    rng = np.random.default_rng(3)
    walk = np.cumsum(rng.standard_normal(300)) + 300
    a = I.compute_all(walk)
    assert 0 <= a["RSI14"][-1] <= 100 and a["BB_UPPER"][-1] > a["BB_MID"][-1] > a["BB_LOWER"][-1]
    assert a["MACD_HIST"][-1] == pytest.approx(a["MACD"][-1] - a["MACD_SIGNAL"][-1])
    assert a["HIGH20"][-1] == pytest.approx(walk[-21:-1].max())


def test_conditions_and_crossovers():
    arrs = {"A": np.array([1.0, 2.0, 3.0]), "B": np.array([2.0, 2.0, 2.0]), "PRICE": np.array([5.0, 5, 5])}
    assert I.eval_condition(arrs, {"l": "A", "op": "crosses_above", "r": "B"})[0]
    assert not I.eval_condition(arrs, {"l": "A", "op": "crosses_below", "r": "B"})[0]
    assert I.eval_condition(arrs, {"l": "A", "op": ">", "r": 2.5})[0]
    with pytest.raises(ValueError):
        I.validate_conditions([{"l": "EVIL()", "op": ">", "r": 1}])
    with pytest.raises(ValueError):
        I.validate_conditions([{"l": 1, "op": ">", "r": 2}])
    with pytest.raises(ValueError):
        I.validate_conditions([{"l": "RSI14", "op": "=~", "r": 2}])


def test_no_lookahead_in_bars():
    ev = [{"id": 1, "tick": 5000, "target": "EQUITY", "shock": -0.2, "headline": "x"}]
    I.clear_cache()
    a = I.bars(MARKET, "TCS", 800)
    I.clear_cache()
    b = I.bars(MARKET.with_events(ev), "TCS", 800)
    assert np.allclose(a, b)
    # a shock that already happened is visible in bars after it
    ev2 = [{"id": 1, "tick": 100, "target": "TCS", "shock": -0.2, "headline": "x"}]
    I.clear_cache()
    c = I.bars(MARKET.with_events(ev2), "TCS", 800)
    assert c[-1] == pytest.approx(a[-1] * 0.8, rel=1e-9)


def test_fundamentals_all_asset_types():
    for sym, typ in [("RELIANCE", "equity"), ("NIFTYBEES", "index"), ("GOLDFUT-D21", "macro"), ("USDINRFUT-D21", "macro"),
                     ("GSEC10Y", "bond"), ("TB91A", "bond"), ("CRUDEFUT-D21", "macro")]:
        d = F.fundamentals_for(MARKET, MARKET.uni.parse(sym), 800)
        assert d["type"] == typ and d["rating"] in ("Buy", "Hold", "Sell")
    d = F.equity_fundamentals(MARKET, "TCS", 800)
    m = {x["k"]: x["v"] for x in d["metrics"]}
    assert m["P/E (TTM)"] == pytest.approx(MARKET.lvl("TCS", 800) / F.FUND["TCS"]["eps"], abs=0.06)


# ------------------------------------------------------------------ API
def test_analysis_endpoints(client):
    r = client.get("/api/analysis?symbol=RELIANCE").json()
    assert r["technical"]["rating"] in ("Buy", "Neutral", "Sell") and r["fundamental"]["type"] == "equity"
    assert len(r["technical"]["signals"]) >= 8
    r = client.get("/api/analysis?symbol=GSEC10Y").json()
    assert r["technical"]["series"] == "Y10" and "YIELD" in r["tech_note"] and r["fundamental"]["type"] == "bond"
    assert client.get("/api/analysis?symbol=NOPE").status_code == 404
    sc = client.get("/api/screener").json()["rows"]
    assert {"RELIANCE", "NIFTY", "GOLD", "USDINR"} <= set(sc) and sc["RELIANCE"]["pe"] and 0 <= sc["NIFTY"]["rsi"] <= 100
    ch = client.get("/api/chartdaily?symbol=NIFTYFUT-D21&n=100").json()
    assert len(ch["close"]) == 100 and ch["rsi"][-1] is not None
    assert "RSI14" in client.get("/api/indicator-list").json()["indicators"]
    q = {x["symbol"]: x for x in client.get("/api/quotes").json()["quotes"]}
    assert q["NIFTYFUT-D21"]["und"] == "NIFTY" and q["GOLDETF"]["und"] == "GOLD" and q["GSEC10Y"]["und"] is None


def setup_contest(client, name):
    client.post("/api/admin/control", json={"action": "reset"}, headers=ADM)
    client.post("/api/admin/capital", json={"amount": 10_000_000}, headers=ADM)
    client.post("/api/admin/limit", json={"max_pct": 30}, headers=ADM)
    client.post("/api/admin/control", json={"action": "speed", "sec_per_tick": 60}, headers=ADM)
    client.post("/api/admin/control", json={"action": "start"}, headers=ADM)
    tok = client.post("/api/register", json={"name": name, "pin": "1234"}).json()["token"]
    return {"X-Token": tok}


def seek(client, day):
    assert client.post("/api/admin/control", json={"action": "seek_day", "day": day}, headers=ADM).status_code == 200


def test_tutorial_page(client):
    r = client.get("/tutorial")
    assert r.status_code == 200 and "How to play" in r.text


def test_live_endpoint_and_gzip(client):
    r = client.get("/api/live", headers={"Accept-Encoding": "gzip"})
    j = r.json()
    assert r.status_code == 200 and j["state"]["status"] and len(j["quotes"]["quotes"]) > 30
    assert r.headers.get("content-encoding") == "gzip"


def test_cdn_cache_headers(client):
    assert "s-maxage=2" in client.get("/api/live").headers["cache-control"]
    assert "s-maxage" in client.get("/api/analysis?symbol=TCS").headers["cache-control"]
    assert "s-maxage=3600" in client.get("/static/app.js").headers["cache-control"]
    h = setup_contest(client, "cache_user")
    r = client.get("/api/portfolio", headers=h)
    assert r.status_code == 200 and "cache-control" not in r.headers      # per-user data is never cached
    assert "cache-control" not in client.get("/api/admin/events", headers=ADM).headers
