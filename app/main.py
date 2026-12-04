"""FastAPI app: REST API + static single-page frontend."""
from __future__ import annotations

import hashlib
import secrets
from contextlib import asynccontextmanager
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from . import config as C
from . import data as D
from . import fundamentals as F
from . import indicators as I
from . import ledger, pricing
from .db import (Event, SessionLocal, State, Trade, User, current_tick, get_setting, init_db, load_events,
                 set_setting)
from .engine import Engine
from .instruments import BONDS, FUTURES, OPTIONS, Universe
from .market import Market
from .trading import TradeError, fill
from .news import AutoNews

STATIC = Path(__file__).parent / "static"

# ------------------------------------------------------------------ market setup
DATA = D.load()


def _pick_start(data: D.MarketData) -> int:
    n = len(data.dates)
    latest = max(1, n - 2 - C.CONTEST_DAYS)
    want = C.REPLAY_START_DATE or ("2020-02-03" if data.source != "synthetic" else "")
    if want:
        for i, d in enumerate(data.dates):
            if d >= want:
                return min(max(i, 1), latest)
    return max(1, latest - 20)


START_IDX = _pick_start(DATA)
ENGINE = Engine(DATA, START_IDX, C.SEED, C.CONTEST_DAYS)
MARKET = Market(ENGINE)
AUTO = AutoNews(ENGINE, C.SEED, C.AUTO_NEWS, C.NEWS_SLOT_TICKS, C.NEWS_RATE)

@asynccontextmanager
async def lifespan(_app):
    init_db()
    yield


app = FastAPI(title="Market Simulator", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=400)      # JSON/JS/CSS compress ~5x: big win on slow Wi-Fi
app.mount("/static", StaticFiles(directory=STATIC), name="static")

# --- CDN caching: public, user-independent GETs are cached at Vercel's edge for a few seconds, so ~120
# contestants polling the same data cost ~1 function call per TTL instead of one each (keeps the free tier enough).
_PUBLIC_TTL = {"/api/live": 2, "/api/state": 2, "/api/quotes": 2, "/api/leaderboard": 3, "/api/news": 5, "/api/curve": 3,
               "/api/screener": 10, "/api/analysis": 8, "/api/history": 4, "/api/chartdaily": 30, "/api/chain": 3}


@app.middleware("http")
async def cache_headers(request, call_next):
    resp = await call_next(request)
    if request.method != "GET" or resp.status_code != 200 or "cache-control" in resp.headers:
        return resp
    path = request.url.path
    ttl = _PUBLIC_TTL.get(path)
    if ttl and not request.headers.get("x-admin"):
        resp.headers["Cache-Control"] = f"public, max-age=0, s-maxage={ttl}, stale-while-revalidate={ttl + 2}"
    elif path.startswith("/static/") or path in ("/", "/tutorial", "/admin"):
        resp.headers["Cache-Control"] = "public, max-age=300, s-maxage=3600"     # edge cache is per deployment, cleared on redeploy
    return resp


def db():
    init_db()
    with SessionLocal() as s:
        yield s


def now_state(s):
    st = s.get(State, 1)
    tick, status = current_tick(st, ENGINE.max_tick)
    return st, tick, status


def start_cash(s) -> float:
    """Capital allotted to every contestant (admin setting, falls back to START_CASH env)."""
    try:
        return float(get_setting(s, "start_cash", str(C.START_CASH)))
    except ValueError:
        return C.START_CASH


def max_conc(s) -> float:
    """Max share of net worth allowed in a single underlying (admin setting, env default)."""
    try:
        return min(max(float(get_setting(s, "max_conc", str(C.MAX_CONCENTRATION))), 0.01), 1.0)
    except ValueError:
        return C.MAX_CONCENTRATION


def events_at(s, tick: int) -> list[dict]:
    """Automatic (momentum-based) news + admin-published news, in time order."""
    return sorted(AUTO.events_upto(tick) + load_events(s), key=lambda e: (e["tick"], e["id"]))


def mkt_at(s, tick: int) -> Market:
    return MARKET.with_events(events_at(s, tick))


def hash_pin(name: str, pin: str) -> str:
    return hashlib.sha256(f"{name.lower()}|{pin}|mktsim".encode()).hexdigest()


def auth_user(s, token: str | None, lock: bool = False) -> User:
    if not token:
        raise HTTPException(401, "Missing token - register or log in first")
    q = select(User).where(User.token == token)
    if lock:
        q = q.with_for_update()
    u = s.scalars(q).first()
    if not u:
        raise HTTPException(401, "Unknown token - please log in again")
    return u


def admin_only(x_admin: str | None = Header(None)):
    if not x_admin or not secrets.compare_digest(x_admin, C.ADMIN_TOKEN):
        raise HTTPException(403, "Bad admin token")


def user_trades(s, uid: int) -> list[dict]:
    return [{"id": t.id, "tick": t.tick, "symbol": t.symbol, "side": t.side, "qty": t.qty, "price": t.price,
             "fee": t.fee} for t in s.scalars(select(Trade).where(Trade.user_id == uid).order_by(Trade.id))]


def clock_str(tick: int) -> str:
    m = (tick % C.TICKS_PER_DAY) + 9 * 60 + 15
    return f"{m // 60:02d}:{m % 60:02d}"


# ------------------------------------------------------------------ public API
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/tutorial")
def tutorial():
    return FileResponse(STATIC / "tutorial.html")


@app.get("/admin")
def admin_page():
    return FileResponse(STATIC / "admin.html")


@app.get("/api/state")
def state(s=Depends(db)):
    st, tick, status = now_state(s)
    day = ENGINE.day_of(tick)
    return {"tick": tick, "day": day, "clock": clock_str(tick), "date": ENGINE.date_of(day), "status": status,
            "sec_per_tick": st.sec_per_tick, "contest_days": ENGINE.max_days, "max_tick": ENGINE.max_tick,
            "start_cash": start_cash(s), "max_concentration": max_conc(s), "data_source": DATA.source, "notes": DATA.notes,
            "ticks_per_day": C.TICKS_PER_DAY, "auto_news": C.AUTO_NEWS, "server_time": time.time()}


@app.get("/api/quotes")
def quotes(s=Depends(db)):
    _, tick, _ = now_state(s)
    mkt = mkt_at(s, tick)
    day = tick // C.TICKS_PER_DAY
    return {"tick": tick, "quotes": [mkt.quote(i, tick) for i in mkt.uni.listed(day)],
            "fx": {k: round(mkt.lvl(k, tick), 4) for k in ("USDINR", "EURINR")},
            "commodities": {"Gold ₹/10g": round(mkt.spot("GOLD", tick), 2), "Silver ₹/kg": round(mkt.spot("SILVER", tick), 2),
                            "Crude ₹/bbl": round(mkt.spot("CRUDE", tick), 2),
                            "XAUUSD": round(mkt.lvl("XAUUSD", tick), 2), "WTI $": round(mkt.lvl("WTI", tick), 2)}}


@app.get("/api/live")
def live(s=Depends(db)):
    """State + quotes in ONE round trip (the browser polls this every few seconds)."""
    return {"state": state(s), "quotes": quotes(s)}


@app.get("/api/curve")
def curve(s=Depends(db)):
    _, tick, _ = now_state(s)
    mkt = mkt_at(s, tick)
    out = mkt.curve(tick)
    y3, y10 = out["y3m"], out["y10"]
    bonds = []
    for sym in BONDS:
        inst = mkt.uni.parse(sym)
        if inst.expiry_tick <= tick:
            continue
        mid = mkt.mid(inst, tick)
        rem = (inst.expiry_tick - tick) / C.TICKS_PER_YEAR
        risk = pricing.bond_risk(tick, inst.coupon, inst.maturity_day, y3, y10)
        bonds.append({"symbol": sym, "name": inst.name, "coupon": inst.coupon, "years": round(rem, 2), "price": round(mid, 3),
                      "ytm": round(pricing.curve_yield(rem, y3, y10), 3), "mod_duration": round(risk["mod_duration"], 3),
                      "convexity": round(risk["convexity"], 2),
                      "dv01_lot": round(risk["dv01_per_100"] * inst.lot, 2)})
    out["bonds"] = bonds
    return out


@app.get("/api/chain")
def chain(underlying: str = "NIFTY", expiry: int | None = None, s=Depends(db)):
    underlying = underlying.upper()
    if underlying not in OPTIONS:
        raise HTTPException(400, f"Options available on: {', '.join(OPTIONS)}")
    _, tick, _ = now_state(s)
    mkt = mkt_at(s, tick)
    exps = Universe.expiries(tick // C.TICKS_PER_DAY)
    expiry = expiry if expiry in exps else exps[0]
    spot = mkt.spot(underlying, tick)
    rows = []
    for k, csym, psym in mkt.uni.chain_symbols(underlying, expiry, spot):
        row = {"strike": k}
        for side, sym in (("call", csym), ("put", psym)):
            inst = mkt.uni.parse(sym)
            g = mkt.option_calc(inst, tick)
            hs = mkt.half_spread(inst, g["price"])
            row[side] = {"symbol": sym, "bid": round(max(g["price"] - hs, 0.05), 2), "ask": round(g["price"] + hs, 2),
                         "mid": round(g["price"], 2), "iv": round(g["iv"] * 100, 2), "delta": round(g["delta"], 3),
                         "gamma": round(g["gamma"], 6), "vega": round(g["vega"], 3), "theta": round(g["theta"], 3)}
        rows.append(row)
    fwd = mkt.forward(underlying, tick, expiry * C.TICKS_PER_DAY - 1)
    return {"underlying": underlying, "expiry": expiry, "expiries": exps, "spot": round(spot, 2), "forward": round(fwd, 2),
            "lot": OPTIONS[underlying], "days_to_expiry": round((expiry * C.TICKS_PER_DAY - 1 - tick) / C.TICKS_PER_DAY, 2),
            "rows": rows}


@app.get("/api/history")
def history(symbol: str, span: int = Query(C.TICKS_PER_DAY * 2, ge=10, le=C.TICKS_PER_DAY * 15), s=Depends(db)):
    _, tick, _ = now_state(s)
    mkt = mkt_at(s, tick)
    try:
        inst = mkt.uni.parse(symbol)
    except KeyError:
        raise HTTPException(404, "Unknown symbol")
    return {"symbol": inst.symbol, "tick": tick, "points": mkt.history(inst, tick, span)}


@app.get("/api/news")
def news(s=Depends(db)):
    _, tick, _ = now_state(s)
    ev = [e for e in events_at(s, tick) if e["tick"] <= tick]
    return {"news": [{**e, "date": ENGINE.date_of(e["tick"] // C.TICKS_PER_DAY), "clock": clock_str(e["tick"])}
                     for e in reversed(ev)][:30]}


# ------------------------------------------------------------------ users
class RegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=30)
    team: str = Field(default="", max_length=30)
    pin: str = Field(min_length=4, max_length=30)


class LoginIn(BaseModel):
    name: str
    pin: str


@app.post("/api/register")
def register(r: RegisterIn, s=Depends(db)):
    name = r.name.strip()
    if s.scalars(select(User).where(func.lower(User.name) == name.lower())).first():
        raise HTTPException(409, "That name is taken - choose another, or log in")
    u = User(name=name, team=r.team.strip(), pin_hash=hash_pin(name, r.pin), token=secrets.token_hex(16))
    s.add(u)
    s.commit()
    return {"token": u.token, "name": u.name}


@app.post("/api/login")
def login(r: LoginIn, s=Depends(db)):
    u = s.scalars(select(User).where(func.lower(User.name) == r.name.strip().lower())).first()
    if not u or u.pin_hash != hash_pin(u.name, r.pin):
        raise HTTPException(401, "Wrong name or PIN")
    return {"token": u.token, "name": u.name}


def allocation(pf: dict) -> dict:
    """How the contestant's capital is spread: cash vs market value by asset class
    (as % of net worth), plus gross notional exposure through futures/options."""
    eq = pf["equity"] or 1.0
    by_cls: dict[str, float] = defaultdict(float)
    expo: dict[str, float] = defaultdict(float)
    for p in pf["positions"]:
        if p["kind"] == "future":
            expo[p["cls"]] += abs(p["qty"] * p["lot"] * p["mid"])
            by_cls["Futures margin P&L"] += p["value"]
        elif p["kind"] == "option":
            by_cls["Options (premium value)"] += p["value"]
        else:
            by_cls[p["cls"]] += p["value"]
    rows = [{"label": "Cash", "value": pf["cash"]}] + [{"label": k, "value": round(v, 2)} for k, v in by_cls.items()]
    for r in rows:
        r["pct"] = round(r["value"] / eq * 100, 2)
    conc = sorted(({"label": k, "pct": round(v / eq * 100, 1)} for k, v in pf.get("exposure", {}).items()),
                  key=lambda r: -abs(r["pct"]))
    return {"rows": rows, "concentration": conc, "futures_exposure": [{"label": k, "notional": round(v, 2), "pct": round(v / eq * 100, 1)}
                                                for k, v in expo.items()]}


def _portfolio(s, u: User, mkt: Market, tick: int) -> dict:
    pf = ledger.compute(user_trades(s, u.id), tick, mkt, start_cash(s))
    pf.pop("_pos")
    pf["start_cash"] = start_cash(s)
    pf["return_pct"] = round((pf["equity"] / pf["start_cash"] - 1) * 100, 3)
    pf["allocation"] = allocation(pf)
    pf["max_concentration"] = max_conc(s)
    return pf


@app.get("/api/portfolio")
def portfolio(x_token: str | None = Header(None), s=Depends(db)):
    u = auth_user(s, x_token)
    _, tick, _ = now_state(s)
    mkt = mkt_at(s, tick)
    pf = _portfolio(s, u, mkt, tick)
    recent = s.scalars(select(Trade).where(Trade.user_id == u.id).order_by(Trade.id.desc()).limit(40))
    pf["trades"] = [{"tick": t.tick, "date": ENGINE.date_of(t.tick // C.TICKS_PER_DAY), "clock": clock_str(t.tick),
                     "symbol": t.symbol, "side": "BUY" if t.side > 0 else "SELL", "qty": t.qty, "price": t.price,
                     "fee": t.fee} for t in recent]
    pf["name"], pf["team"], pf["tick"] = u.name, u.team, tick
    return pf


class OrderIn(BaseModel):
    symbol: str
    side: Literal["buy", "sell"]
    qty: int = Field(ge=1, le=C.MAX_ORDER_LOTS)


@app.post("/api/order")
def order(o: OrderIn, x_token: str | None = Header(None), s=Depends(db)):
    u = auth_user(s, x_token)
    _, tick, status = now_state(s)
    if status != "running":
        raise HTTPException(400, f"Market is {status} - orders are only accepted while it is running")
    mkt = mkt_at(s, tick)
    cash0, cap = start_cash(s), max_conc(s)
    u = auth_user(s, x_token, lock=True)
    try:
        inst = mkt.uni.parse(o.symbol)
    except KeyError:
        raise HTTPException(400, f"Unknown symbol {o.symbol}")
    side = 1 if o.side == "buy" else -1
    try:
        row, after = fill(s, u.id, inst, side, o.qty, tick, mkt, user_trades(s, u.id), cash0, cap)
    except TradeError as ex:
        s.rollback()
        raise HTTPException(400, str(ex))
    s.commit()
    return {"filled": True, "symbol": inst.symbol, "side": o.side, "qty": o.qty, "price": row["price"], "fee": row["fee"],
            "equity": after["equity"], "free_funds": after["free_funds"], "margin": after["margin"]}


_lb_cache = {"t": 0.0, "tick": -1, "rows": []}
_lb_lock = threading.Lock()


@app.get("/api/leaderboard")
def leaderboard(s=Depends(db)):
    _, tick, _ = now_state(s)
    with _lb_lock:
        if time.time() - _lb_cache["t"] < 2.0:           # short TTL cache per instance
            return {"tick": _lb_cache["tick"], "rows": _lb_cache["rows"]}
    mkt = mkt_at(s, tick)
    by = defaultdict(list)
    for t in s.scalars(select(Trade).order_by(Trade.id)):
        by[t.user_id].append({"id": t.id, "tick": t.tick, "symbol": t.symbol, "side": t.side, "qty": t.qty,
                              "price": t.price, "fee": t.fee})
    rows = []
    cash0 = start_cash(s)
    for u in s.scalars(select(User)):
        pf = ledger.compute(by[u.id], tick, mkt, cash0)
        rows.append({"name": u.name, "team": u.team, "equity": pf["equity"],
                     "return_pct": round((pf["equity"] / cash0 - 1) * 100, 3), "trades": len(by[u.id]),
                     "margin": pf["margin"]})
    rows.sort(key=lambda r: -r["equity"])
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    with _lb_lock:
        _lb_cache.update(t=time.time(), tick=tick, rows=rows)
    return {"tick": tick, "rows": rows}



# ------------------------------------------------------------------ analysis (technical + fundamental)
def _inst_or_404(mkt, symbol: str):
    try:
        return mkt.uni.parse(symbol)
    except KeyError:
        raise HTTPException(404, "Unknown symbol")


@app.get("/api/analysis")
def analysis(symbol: str, s=Depends(db)):
    _, tick, _ = now_state(s)
    mkt = mkt_at(s, tick)
    inst = _inst_or_404(mkt, symbol)
    name, note = I.series_name(inst)
    return {"symbol": inst.symbol, "name": inst.name, "kind": inst.kind, "tick": tick,
            "technical": I.snapshot(mkt, name, tick) if name else None, "tech_note": note,
            "fundamental": F.fundamentals_for(mkt, inst, tick)}


@app.get("/api/chartdaily")
def chartdaily(symbol: str, n: int = Query(250, ge=30, le=600), s=Depends(db)):
    _, tick, _ = now_state(s)
    mkt = mkt_at(s, tick)
    name, _ = I.series_name(_inst_or_404(mkt, symbol))
    if not name:
        raise HTTPException(400, "No series for this instrument")
    return I.daily_chart(mkt, name, tick, n)


_screen = {"key": None, "data": None}


@app.get("/api/screener")
def screener(s=Depends(db)):
    """Compact technical + fundamental line per underlying (refreshed every 75 ticks)."""
    _, tick, _ = now_state(s)
    key = tick // 75
    if _screen["key"] == key:
        return _screen["data"]
    mkt = mkt_at(s, tick)
    rows = {}
    for name in I.SERIES:
        if name in ("Y3M", "Y10"):
            continue
        snap = I.snapshot(mkt, name, tick)
        sma50 = snap["indicators"].get("SMA50")
        row = {"rsi": snap["indicators"].get("RSI14"), "trend": None if not sma50 else round((snap["price"] / sma50 - 1) * 100, 2),
               "rating": snap["rating"], "score": snap["score"], "ret1m": snap["returns"]["1M"]}
        row.update(F.summary(mkt, name, tick))
        rows[name] = row
    data = {"tick": tick, "rows": rows}
    _screen.update(key=key, data=data)
    return data


@app.get("/api/indicator-list")
def indicator_list():
    return {"indicators": I.INDICATORS, "ops": list(I.OPS)}


# ------------------------------------------------------------------ admin
class ControlIn(BaseModel):
    action: Literal["start", "pause", "resume", "reset", "speed", "seek_day"]
    sec_per_tick: float | None = Field(default=None, gt=0.001, le=60)
    day: int | None = Field(default=None, ge=0)


@app.post("/api/admin/control", dependencies=[Depends(admin_only)])
def control(c: ControlIn, s=Depends(db)):
    st, tick, status = now_state(s)
    if c.action in ("start", "resume"):
        if status == "finished":
            raise HTTPException(400, "Contest finished - reset to run again")
        st.base_tick, st.anchor_ts, st.status = tick, time.time(), "running"
    elif c.action == "pause":
        st.base_tick, st.status = tick, "paused"
    elif c.action == "speed":
        if not c.sec_per_tick:
            raise HTTPException(400, "sec_per_tick required")
        st.base_tick, st.anchor_ts, st.sec_per_tick = tick, time.time(), c.sec_per_tick
    elif c.action == "seek_day":
        if c.day is None or c.day >= ENGINE.max_days:
            raise HTTPException(400, "day out of range")
        st.base_tick, st.anchor_ts = c.day * C.TICKS_PER_DAY, time.time()
    elif c.action == "reset":
        s.execute(delete(Trade))
        s.execute(delete(Event))
        st.status, st.base_tick, st.anchor_ts = "idle", 0, 0.0
    s.commit()
    I.clear_cache()
    _lb_cache["t"] = 0.0
    _, new_tick, new_status = now_state(s)
    return {"ok": True, "tick": new_tick, "status": new_status}


class CapitalIn(BaseModel):
    amount: float = Field(ge=10_000, le=10_000_000_000)


@app.post("/api/admin/capital", dependencies=[Depends(admin_only)])
def set_capital(c: CapitalIn, s=Depends(db)):
    """Set the virtual capital every contestant starts with. Locked once anyone has traded
    (otherwise people's returns would be computed against different bases) - use Reset first."""
    if s.scalars(select(Trade).limit(1)).first():
        raise HTTPException(400, "Trades already exist - reset the contest before changing starting capital")
    set_setting(s, "start_cash", str(round(c.amount, 2)))
    _lb_cache["t"] = 0.0
    return {"ok": True, "start_cash": c.amount}


class LimitIn(BaseModel):
    max_pct: float = Field(ge=5, le=100)


@app.post("/api/admin/limit", dependencies=[Depends(admin_only)])
def set_limit(l: LimitIn, s=Depends(db)):
    """Max % of net worth in any single underlying (100 = no limit). Applies to new orders only."""
    set_setting(s, "max_conc", str(l.max_pct / 100))
    return {"ok": True, "max_pct": l.max_pct}


class EventIn(BaseModel):
    target: str = Field(min_length=2, max_length=20)
    shock: float = Field(ge=-0.5, le=0.5)     # fraction for prices; percentage points for RATES
    headline: str = Field(min_length=3, max_length=200)
    delay_ticks: int = Field(default=0, ge=0, le=C.TICKS_PER_DAY * 5)


@app.post("/api/admin/event", dependencies=[Depends(admin_only)])
def add_event(e: EventIn, s=Depends(db)):
    _, tick, _ = now_state(s)
    s.add(Event(tick=min(tick + e.delay_ticks, ENGINE.max_tick), target=e.target.upper(), shock=e.shock, headline=e.headline))
    s.commit()
    return {"ok": True, "tick": tick + e.delay_ticks}


@app.delete("/api/admin/event/{eid}", dependencies=[Depends(admin_only)])
def del_event(eid: int, s=Depends(db)):
    s.execute(delete(Event).where(Event.id == eid))
    s.commit()
    I.clear_cache()
    return {"ok": True}


@app.get("/api/admin/events", dependencies=[Depends(admin_only)])
def list_events(s=Depends(db)):
    return {"events": load_events(s)}
