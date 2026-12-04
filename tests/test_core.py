import math
import os
import sys
import tempfile

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["ADMIN_TOKEN"] = "adm"
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from fastapi.testclient import TestClient

from app import config as C
from app import ledger, pricing
from app.main import ENGINE, MARKET, app

TPD = C.TICKS_PER_DAY


# ---------------------------------------------------------------- pricing
def test_put_call_parity():
    F, K, T, r, s = 100.0, 95.0, 0.5, 0.06, 0.25
    c, p = pricing.black(F, K, T, r, s, True), pricing.black(F, K, T, r, s, False)
    assert abs((c - p) - math.exp(-r * T) * (F - K)) < 1e-9


def test_delta_matches_finite_difference():
    S, K, T, r, s = 100.0, 100.0, 0.25, 0.05, 0.2
    F = lambda x: x * math.exp(0.03 * T)
    g = pricing.greeks(S, F(S), K, T, r, s, True)
    h = 0.01
    fd = (pricing.black(F(S + h), K, T, r, s, True) - pricing.black(F(S - h), K, T, r, s, True)) / (2 * h)
    assert abs(g["delta"] - fd) < 1e-4


def test_bond_par_when_coupon_equals_flat_yield():
    # flat curve at 7%: a 7% bond must price at par on a coupon date
    t = 126 * TPD - 1 - 126 * TPD + 1  # tick 0 corresponds to just after a coupon boundary
    p = pricing.bond_price(0, 7.0, 252, 7.0, 7.0)
    assert 99.0 < p < 101.5


def test_bond_price_falls_when_yields_rise_and_convexity_positive():
    lo = pricing.bond_price(0, 7.1, 2520, 5.5, 6.6)
    hi = pricing.bond_price(0, 7.1, 2520, 6.5, 7.6)
    assert hi < lo
    r = pricing.bond_risk(0, 7.1, 2520, 5.5, 6.6)
    assert r["mod_duration"] > 5 and r["convexity"] > 0


# ---------------------------------------------------------------- engine
def test_engine_deterministic_and_continuous():
    a = ENGINE.raw("NIFTY", 1234)
    ENGINE._path.cache_clear()
    assert a == ENGINE.raw("NIFTY", 1234)
    # day boundary continuity (close of day d == open of day d+1)
    assert abs(ENGINE.raw("NIFTY", TPD - 1) / ENGINE.raw("NIFTY", TPD) - 1) < 0.02


def test_event_shock_applies():
    m = MARKET.with_events([{"tick": 10, "target": "EQUITY", "shock": -0.10, "headline": "x"}])
    assert abs(m.lvl("TCS", 11) / MARKET.lvl("TCS", 11) - 0.9) < 1e-9
    assert m.lvl("TCS", 9) == MARKET.lvl("TCS", 9)


# ---------------------------------------------------------------- ledger
def tr(i, tick, sym, side, qty, px, fee=0.0):
    return {"id": i, "tick": tick, "symbol": sym, "side": side, "qty": qty, "price": px, "fee": fee}


def test_equity_roundtrip_cash():
    pf = ledger.compute([tr(1, 0, "TCS", 1, 10, 100.0), tr(2, 5, "TCS", -1, 10, 110.0)], 10, MARKET, 1000.0)
    assert pf["cash"] == pytest.approx(1100.0) and pf["positions"] == []
    assert pf["realized"] == pytest.approx(100.0)


def test_future_pnl_and_expiry_settlement():
    sym = "NIFTYFUT-D21"
    inst = MARKET.uni.parse(sym)
    t0 = 0
    f0 = MARKET.mid(inst, t0)
    pf = ledger.compute([tr(1, t0, sym, 1, 2, f0)], inst.expiry_tick + 5, MARKET, 1e6)
    spot = MARKET.spot("NIFTY", inst.expiry_tick)
    assert pf["positions"] == []
    assert pf["cash"] == pytest.approx(1e6 + 2 * 75 * (spot - f0))


def test_long_option_expiry_pays_intrinsic():
    und = "NIFTY"
    k = MARKET.uni.step[und] * round(MARKET.spot(und, 0) / MARKET.uni.step[und])
    sym = f"NIFTY-C-{MARKET.uni.fmt_strike(k)}-D21"
    inst = MARKET.uni.parse(sym)
    prem = MARKET.mid(inst, 0)
    pf = ledger.compute([tr(1, 0, sym, 1, 1, prem)], inst.expiry_tick, MARKET, 1e6)
    intrinsic = max(MARKET.spot(und, inst.expiry_tick) - k, 0)
    assert pf["cash"] == pytest.approx(1e6 - 75 * prem + 75 * intrinsic)


def test_bond_coupon_and_maturity():
    sym = "TB91A"
    pf = ledger.compute([tr(1, 0, sym, 1, 1, 98.0)], 63 * TPD, MARKET, 1e6)
    assert pf["cash"] == pytest.approx(1e6 - 100 * 98.0 + 100 * 100.0)
    assert pf["positions"] == []


def test_short_option_margin_positive():
    k = MARKET.uni.step["NIFTY"] * round(MARKET.spot("NIFTY", 0) / MARKET.uni.step["NIFTY"])
    sym = f"NIFTY-P-{MARKET.uni.fmt_strike(k)}-D21"
    pf = ledger.compute([tr(1, 0, sym, -1, 1, MARKET.mid(MARKET.uni.parse(sym), 0))], 0, MARKET, 1e7)
    assert pf["margin"] > 0 and pf["free_funds"] < pf["cash"]


# ---------------------------------------------------------------- API
@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_full_flow(client):
    adm = {"X-Admin": "adm"}
    assert client.post("/api/admin/control", json={"action": "reset"}, headers=adm).status_code == 200
    r = client.post("/api/register", json={"name": "alice", "pin": "1234", "team": "A"})
    assert r.status_code == 200
    h = {"X-Token": r.json()["token"]}
    assert client.post("/api/register", json={"name": "Alice", "pin": "1234"}).status_code == 409
    assert client.post("/api/login", json={"name": "alice", "pin": "bad"}).status_code == 401

    # market closed until started
    assert client.post("/api/order", json={"symbol": "TCS", "side": "buy", "qty": 1}, headers=h).status_code == 400
    assert client.post("/api/admin/control", json={"action": "start"}).status_code == 403
    assert client.post("/api/admin/control", json={"action": "start"}, headers=adm).status_code == 200
    assert client.post("/api/admin/control", json={"action": "pause"}, headers=adm).status_code == 200

    # paused -> reject; resume with a very slow clock so tick stays put
    client.post("/api/admin/control", json={"action": "speed", "sec_per_tick": 60}, headers=adm)
    client.post("/api/admin/control", json={"action": "resume"}, headers=adm)

    q = client.get("/api/quotes").json()
    assert len(q["quotes"]) > 30
    o = client.post("/api/order", json={"symbol": "TCS", "side": "buy", "qty": 10}, headers=h)
    assert o.status_code == 200, o.text
    assert client.post("/api/order", json={"symbol": "TCS", "side": "sell", "qty": 11}, headers=h).status_code == 400
    assert client.post("/api/order", json={"symbol": "NIFTYFUT-D21", "side": "sell", "qty": 1}, headers=h).status_code == 200
    # absurd size must be refused on margin
    assert client.post("/api/order", json={"symbol": "NIFTYFUT-D21", "side": "buy", "qty": 5000}, headers=h).status_code == 400
    pf = client.get("/api/portfolio", headers=h).json()
    assert pf["equity"] < C.START_CASH and len(pf["positions"]) == 2     # paid spread + fees
    assert pf["margin"] > 0
    lb = client.get("/api/leaderboard").json()
    assert lb["rows"][0]["name"] == "alice"

    ch = client.get("/api/chain?underlying=NIFTY").json()
    assert len(ch["rows"]) == 21 and ch["rows"][10]["call"]["iv"] > 5
    atm = ch["rows"][10]["call"]["symbol"]
    assert client.post("/api/order", json={"symbol": atm, "side": "buy", "qty": 2}, headers=h).status_code == 200
    assert client.get("/api/curve").json()["bonds"]
    assert client.get("/api/history?symbol=NIFTY").json()["points"]
    assert client.post("/api/admin/event", json={"target": "RATES", "shock": 0.5, "headline": "RBI hikes 50bp"}, headers=adm).status_code == 200
    assert client.get("/api/news").json()["news"][0]["target"] == "RATES"


# ---------------------------------------------------------------- auto news
def test_auto_news_deterministic_and_reasonable():
    from app.main import AUTO
    ev1 = AUTO.events_upto(ENGINE.max_tick)
    AUTO._slot_event.cache_clear()
    ev2 = AUTO.events_upto(ENGINE.max_tick)
    assert ev1 == ev2 and 30 < len(ev1) < 160                      # ~2.5/day over 30 days
    assert all(e["tick"] <= ENGINE.max_tick and e["headline"] for e in ev1)
    assert AUTO.events_upto(10) == [e for e in ev1 if e["tick"] <= 10]


def test_momentum_tilts_direction():
    from app.news import up_prob
    assert up_prob(2) > up_prob(0) == 0.5 > up_prob(-2)
    assert 0.15 <= up_prob(-99) and up_prob(99) <= 0.85


def test_auto_news_follows_momentum_statistically():
    from app.main import AUTO
    ups = downs = 0
    z_up = []
    for e in AUTO.events_upto(ENGINE.max_tick):
        z = AUTO.momentum_z(e["target"], e["tick"])
        if abs(z) >= 1.0:
            if (e["shock"] > 0) == (z > 0):
                ups += 1
            else:
                downs += 1
    assert ups + downs == 0 or ups >= downs      # with-trend stories outnumber counter-trend ones


# ---------------------------------------------------------------- starting capital
def test_admin_sets_capital_and_allocation(client):
    adm = {"X-Admin": "adm"}
    client.post("/api/admin/control", json={"action": "reset"}, headers=adm)
    assert client.post("/api/admin/capital", json={"amount": 500}, headers=adm).status_code == 422      # too small
    assert client.post("/api/admin/capital", json={"amount": 2_000_000}, headers=adm).status_code == 200
    assert client.get("/api/state").json()["start_cash"] == 2_000_000
    t = client.post("/api/register", json={"name": "bob", "pin": "9999"}).json()["token"]
    h = {"X-Token": t}
    client.post("/api/admin/control", json={"action": "speed", "sec_per_tick": 60}, headers=adm)
    client.post("/api/admin/control", json={"action": "start"}, headers=adm)
    pf = client.get("/api/portfolio", headers=h).json()
    assert pf["start_cash"] == 2_000_000 and pf["equity"] == 2_000_000 and pf["return_pct"] == 0
    assert client.post("/api/order", json={"symbol": "TCS", "side": "buy", "qty": 100}, headers=h).status_code == 200
    assert client.post("/api/order", json={"symbol": "GSEC10Y", "side": "buy", "qty": 30}, headers=h).status_code == 200
    # too big for 20 lakh must be refused
    assert client.post("/api/order", json={"symbol": "INFY", "side": "buy", "qty": 5000}, headers=h).status_code == 400
    al = client.get("/api/portfolio", headers=h).json()["allocation"]
    labels = {r["label"] for r in al["rows"]}
    assert {"Cash", "Equity", "Bond"} <= labels
    assert abs(sum(r["pct"] for r in al["rows"]) - 100) < 0.5
    # locked once trades exist
    assert client.post("/api/admin/capital", json={"amount": 3_000_000}, headers=adm).status_code == 400
    client.post("/api/admin/control", json={"action": "reset"}, headers=adm)
    assert client.post("/api/admin/capital", json={"amount": 10_000_000}, headers=adm).status_code == 200


# ---------------------------------------------------------------- concentration cap
def test_concentration_cap_20pct(client):
    adm = {"X-Admin": "adm"}
    client.post("/api/admin/control", json={"action": "reset"}, headers=adm)
    client.post("/api/admin/capital", json={"amount": 10_000_000}, headers=adm)
    client.post("/api/admin/limit", json={"max_pct": 20}, headers=adm)
    assert client.get("/api/state").json()["max_concentration"] == 0.2
    h = {"X-Token": client.post("/api/register", json={"name": "carol", "pin": "1111"}).json()["token"]}
    client.post("/api/admin/control", json={"action": "speed", "sec_per_tick": 60}, headers=adm)
    client.post("/api/admin/control", json={"action": "start"}, headers=adm)
    o = lambda sym, side, q: client.post("/api/order", json={"symbol": sym, "side": side, "qty": q}, headers=h)
    px = {q["symbol"]: q["mid"] for q in client.get("/api/quotes").json()["quotes"]}
    n15 = int(0.15 * 10_000_000 / px["RELIANCE"])
    assert o("RELIANCE", "buy", n15).status_code == 200                          # ~15%
    r = o("RELIANCE", "buy", int(0.08 * 10_000_000 / px["RELIANCE"]))           # -> ~23%
    assert r.status_code == 400 and "Concentration limit" in r.json()["detail"]
    assert o("TCS", "buy", int(0.15 * 10_000_000 / px["TCS"])).status_code == 200   # other asset is fine
    # futures on the same underlying count together with the stock
    assert o("RELIANCEFUT-D21", "buy", int(0.08 * 10_000_000 / (500 * px["RELIANCEFUT-D21"])) + 1).status_code == 400
    assert o("RELIANCEFUT-D21", "sell", 3).status_code == 200                    # hedge reduces net exposure
    al = client.get("/api/portfolio", headers=h).json()["allocation"]["concentration"]
    assert {c["label"] for c in al} >= {"RELIANCE", "TCS"} and max(abs(c["pct"]) for c in al) <= 20.5
    assert o("RELIANCE", "sell", n15 // 2).status_code == 200                    # reducing always allowed
    # admin can relax the limit
    assert client.post("/api/admin/limit", json={"max_pct": 4}, headers=adm).status_code == 422
    assert client.post("/api/admin/limit", json={"max_pct": 100}, headers=adm).status_code == 200
    assert o("RELIANCE", "buy", int(0.30 * 10_000_000 / px["RELIANCE"])).status_code == 200
    client.post("/api/admin/limit", json={"max_pct": 20}, headers=adm)
    client.post("/api/admin/control", json={"action": "reset"}, headers=adm)
