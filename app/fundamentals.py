"""Fundamental analysis data.

Equities: per-share fundamentals are ILLUSTRATIVE approximations (rounded, static - they do
not update with real company results). Valuation ratios (P/E, P/B, yields, market cap) are
computed LIVE from the simulated price. Override with real numbers via data/fundamentals.csv
(columns: symbol,eps,bvps,dps,shares_cr,roe,debt_equity,net_margin,op_margin,rev_growth) -
scripts/fetch_data.py --fundamentals writes that file from Yahoo Finance.

FX / commodities / bonds have no company fundamentals; they get the standard macro-style
measures instead (carry & basis, valuation vs 1-year average, curve shape, duration/convexity).
"""
from __future__ import annotations

import csv
import math
import statistics

import numpy as np

from . import indicators as I
from . import pricing
from .config import DATA_DIR, EUR_RATE, TICKS_PER_DAY, TICKS_PER_YEAR, USD_RATE
from .data import EQUITIES

# symbol: eps, bvps, dps (Rs/share), shares_cr, roe %, debt/equity, net margin %, op margin %, revenue growth %
FUND = {
    "RELIANCE": dict(eps=60.0, bvps=640.0, dps=6.5, shares_cr=1353, roe=9.5, debt_equity=0.38, net_margin=7.5, op_margin=15.0, rev_growth=7.0),
    "TCS": dict(eps=135.0, bvps=270.0, dps=100.0, shares_cr=362, roe=50.0, debt_equity=0.0, net_margin=19.0, op_margin=25.0, rev_growth=5.0),
    "HDFCBANK": dict(eps=47.0, bvps=330.0, dps=22.0, shares_cr=765, roe=14.0, debt_equity=None, net_margin=25.0, op_margin=None, rev_growth=12.0),
    "INFY": dict(eps=64.0, bvps=210.0, dps=43.0, shares_cr=414, roe=31.0, debt_equity=0.08, net_margin=17.0, op_margin=21.0, rev_growth=4.0),
    "ICICIBANK": dict(eps=68.0, bvps=330.0, dps=11.0, shares_cr=714, roe=17.0, debt_equity=None, net_margin=27.0, op_margin=None, rev_growth=13.0),
    "ITC": dict(eps=16.5, bvps=55.0, dps=14.5, shares_cr=1251, roe=28.0, debt_equity=0.0, net_margin=27.0, op_margin=35.0, rev_growth=6.0),
    "SBIN": dict(eps=80.0, bvps=600.0, dps=15.0, shares_cr=892, roe=17.0, debt_equity=None, net_margin=11.0, op_margin=None, rev_growth=10.0),
    "BHARTIARTL": dict(eps=45.0, bvps=250.0, dps=16.0, shares_cr=600, roe=14.0, debt_equity=1.6, net_margin=11.0, op_margin=55.0, rev_growth=18.0),
    "LT": dict(eps=130.0, bvps=640.0, dps=34.0, shares_cr=137.5, roe=15.0, debt_equity=1.1, net_margin=6.5, op_margin=11.0, rev_growth=15.0),
    "HINDUNILVR": dict(eps=44.0, bvps=215.0, dps=53.0, shares_cr=235, roe=20.0, debt_equity=0.0, net_margin=17.0, op_margin=24.0, rev_growth=3.0),
}
INDEX_PE, INDEX_PB, INDEX_DY = 22.0, 3.6, 1.3     # Nifty reference valuation at contest start (illustrative)
SOURCE = "illustrative"
_loaded = False


def _load_csv():
    global _loaded, SOURCE
    if _loaded:
        return
    _loaded = True
    path = DATA_DIR / "fundamentals.csv"
    if not path.exists():
        return
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            sym = (row.get("symbol") or "").strip().upper()
            if sym not in EQUITIES:
                continue
            cur = FUND.setdefault(sym, {})
            for k in ("eps", "bvps", "dps", "shares_cr", "roe", "debt_equity", "net_margin", "op_margin", "rev_growth"):
                try:
                    cur[k] = float(row[k]) if row.get(k) not in (None, "") else None
                except ValueError:
                    pass
    SOURCE = "csv"


def _med(vals):
    vals = [v for v in vals if v]
    return statistics.median(vals) if vals else None


def _peer_pe(sym: str, price_of) -> tuple[float | None, str]:
    """Median P/E of sector peers (or of the whole universe if the sector has no peers)."""
    sector = EQUITIES[sym][1]
    peers = [s for s in FUND if s != sym and EQUITIES[s][1] == sector]
    label = f"{sector} peers"
    if not peers:
        peers, label = [s for s in FUND if s != sym], "all stocks"
    return _med([price_of(s) / FUND[s]["eps"] for s in peers if FUND[s].get("eps")]), label


def _f(x, d=2):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), d)


def equity_fundamentals(mkt, sym: str, tick: int) -> dict:
    _load_csv()
    f = FUND[sym]
    price = mkt.lvl(sym, tick)
    pe, pb = price / f["eps"], price / f["bvps"]
    peer_pe, peer_label = _peer_pe(sym, lambda s: mkt.lvl(s, tick))
    rel = pe / peer_pe if peer_pe else None
    valuation = "Cheap" if rel and rel < 0.85 else "Expensive" if rel and rel > 1.15 else "Fair"
    bank = f.get("debt_equity") is None
    checks = [("ROE above 15%", f["roe"] is not None and f["roe"] > 15),
              ("Net margin above 10%", f["net_margin"] is not None and f["net_margin"] > 10),
              ("Revenue growth above 8%", f["rev_growth"] is not None and f["rev_growth"] > 8)]
    if not bank:
        checks.append(("Debt/equity below 1", f["debt_equity"] is not None and f["debt_equity"] < 1))
    else:
        checks.append(("P/B below 3 (bank)", pb < 3))
    quality = sum(1 for _, ok in checks if ok)
    rating = "Buy" if valuation == "Cheap" and quality >= 3 else "Sell" if valuation == "Expensive" and quality <= 1 else "Hold"
    return {
        "type": "equity", "name": EQUITIES[sym][0], "sector": EQUITIES[sym][1], "source": SOURCE,
        "price": _f(price), "market_cap_cr": _f(price * f["shares_cr"], 0),
        "metrics": [
            {"k": "P/E (TTM)", "v": _f(pe, 1), "note": f"{peer_label} median {_f(peer_pe, 1)}"},
            {"k": "P/B", "v": _f(pb, 2)}, {"k": "Earnings yield %", "v": _f(f["eps"] / price * 100)},
            {"k": "Dividend yield %", "v": _f(f["dps"] / price * 100)}, {"k": "EPS (₹)", "v": _f(f["eps"])},
            {"k": "Book value/share (₹)", "v": _f(f["bvps"])}, {"k": "ROE %", "v": _f(f["roe"], 1)},
            {"k": "Debt / equity", "v": _f(f["debt_equity"]), "note": "n/a for banks" if bank else ""},
            {"k": "Net margin %", "v": _f(f["net_margin"], 1)}, {"k": "Operating margin %", "v": _f(f["op_margin"], 1)},
            {"k": "Revenue growth %", "v": _f(f["rev_growth"], 1)},
            {"k": "PEG (P/E ÷ growth)", "v": _f(pe / f["rev_growth"]) if f.get("rev_growth") else None},
        ],
        "valuation": valuation, "relative_pe": _f(rel, 2), "quality_score": quality, "quality_max": len(checks),
        "quality_checks": [{"k": k, "ok": ok} for k, ok in checks], "rating": rating,
        "note": "Per-share fundamentals are illustrative approximations (not live company data); valuation ratios update live with the simulated price."
                if SOURCE == "illustrative" else "Per-share fundamentals loaded from data/fundamentals.csv; valuation ratios update live with price.",
    }


def index_fundamentals(mkt, tick: int) -> dict:
    ref = mkt.lvl("NIFTY", 0)
    px = mkt.lvl("NIFTY", tick)
    pe = INDEX_PE * px / ref
    return {"type": "index", "name": "Nifty 50", "source": SOURCE, "price": _f(px),
            "metrics": [{"k": "P/E (assumes flat earnings)", "v": _f(pe, 1)}, {"k": "P/B", "v": _f(INDEX_PB * px / ref)},
                        {"k": "Dividend yield %", "v": _f(INDEX_DY * ref / px)},
                        {"k": "Earnings yield %", "v": _f(100 / pe)},
                        {"k": "Earnings yield - 10Y G-sec (pp)", "v": _f(100 / pe - mkt.lvl("Y10", tick))}],
            "valuation": "Expensive" if pe > INDEX_PE * 1.15 else "Cheap" if pe < INDEX_PE * 0.85 else "Fair",
            "rating": "Hold",
            "note": "Index valuation is a rough illustration anchored at contest start; P/E moves with the index level."}


def _zscore(a: np.ndarray, n: int = 252):
    w = a[-n:]
    sd = float(w.std())
    return (float(a[-1]) - float(w.mean())) / sd if sd > 0 else 0.0


def macro_fundamentals(mkt, und: str, tick: int) -> dict:
    """FX and commodities: valuation vs 1y average, carry/basis, curve shape."""
    a = I.bars(mkt, und, tick)
    px = float(a[-1])
    z = _zscore(a)
    r = mkt.rate(tick)
    day = tick // TICKS_PER_DAY
    e1, e2 = (d * TICKS_PER_DAY - 1 for d in [(day // 21 + 1) * 21, (day // 21 + 2) * 21])
    f1, f2 = mkt.forward(und, tick, e1), mkt.forward(und, tick, e2)
    T1 = max(e1 - tick, 1) / TICKS_PER_YEAR
    carry_ann = (f1 / px - 1) / T1 * 100
    slope = (f2 / f1 - 1) / (21 * TICKS_PER_DAY / TICKS_PER_YEAR) * 100
    val = "Rich vs 1Y avg" if z > 1 else "Cheap vs 1Y avg" if z < -1 else "Near 1Y avg"
    m = [{"k": "Spot (₹)", "v": _f(px)}, {"k": "1Y average (₹)", "v": _f(float(a[-252:].mean()))},
         {"k": "Valuation z-score (1Y)", "v": _f(z), "note": val},
         {"k": "52w high / low (₹)", "v": f"{a[-252:].max():,.2f} / {a[-252:].min():,.2f}"},
         {"k": "Futures basis, annualised %", "v": _f(carry_ann), "note": "near-month vs spot"},
         {"k": "Curve D21→D42, annualised %", "v": _f(slope), "note": "Contango" if slope > 0.3 else "Backwardation" if slope < -0.3 else "Flat"}]
    if und in ("USDINR", "EURINR"):
        foreign = USD_RATE if und == "USDINR" else EUR_RATE
        m += [{"k": "INR 3M rate %", "v": _f(r * 100)}, {"k": "Foreign rate %", "v": _f(foreign * 100)},
              {"k": "Rate differential (carry) pp", "v": _f((r - foreign) * 100), "note": "positive = forward premium on the foreign currency"}]
    if und in ("GOLD", "SILVER"):
        au, ag = mkt.lvl("XAUUSD", tick), mkt.lvl("XAGUSD", tick)
        hist_ratio = I.bars(mkt, "XAUUSD", tick)[-252:] / I.bars(mkt, "XAGUSD", tick)[-252:]
        m += [{"k": "Gold/Silver ratio (USD oz)", "v": _f(au / ag, 1), "note": f"1Y average {np.mean(hist_ratio):.1f}"},
              {"k": "Dollar price (per oz)", "v": _f(au if und == "GOLD" else ag)},
              {"k": "Real 10Y yield proxy (10Y G-sec − 4% inflation)", "v": _f(mkt.lvl("Y10", tick) - 4.0), "note": "higher real yields weigh on gold"}]
    if und == "CRUDE":
        m += [{"k": "WTI price ($/bbl)", "v": _f(mkt.lvl("WTI", tick))}]
    rating = "Buy" if z < -1 else "Sell" if z > 1 else "Hold"
    return {"type": "macro", "name": und, "source": "computed", "price": _f(px), "metrics": m, "valuation": val, "rating": rating,
            "note": "Valuation z-score compares today's level with its own 1-year range; carry/basis come from the cost-of-carry futures model."}


def bond_fundamentals(mkt, inst, tick: int) -> dict:
    y3, y10 = mkt.lvl("Y3M", tick), mkt.lvl("Y10", tick)
    price = mkt.mid(inst, tick)
    rem = max((inst.expiry_tick - tick) / TICKS_PER_YEAR, 0)
    ytm = pricing.curve_yield(rem, y3, y10)
    risk = pricing.bond_risk(tick, inst.coupon, inst.maturity_day, y3, y10)
    ya = I.bars(mkt, "Y10", tick)
    z = _zscore(ya)
    val = "Cheap (yield high vs 1Y)" if z > 1 else "Rich (yield low vs 1Y)" if z < -1 else "Fair"
    m = [{"k": "Dirty price (per ₹100)", "v": _f(price, 3)}, {"k": "Yield to maturity %", "v": _f(ytm, 3)},
         {"k": "Coupon %", "v": _f(inst.coupon, 2)}, {"k": "Current yield %", "v": _f(inst.coupon / price * 100 if price else 0, 2)},
         {"k": "Years to maturity", "v": _f(rem, 2)}, {"k": "Modified duration", "v": _f(risk["mod_duration"], 2)},
         {"k": "Convexity", "v": _f(risk["convexity"], 1)}, {"k": "DV01 per lot (₹)", "v": _f(risk["dv01_per_100"] * inst.lot, 2)},
         {"k": "Spread vs 3M (bp)", "v": _f((ytm - y3) * 100, 0)}, {"k": "10Y-3M slope (bp)", "v": _f((y10 - y3) * 100, 0),
         "note": "Inverted curve" if y10 < y3 else "Normal curve"},
         {"k": "10Y yield z-score (1Y)", "v": _f(z), "note": val}]
    return {"type": "bond", "name": inst.name, "source": "computed", "price": _f(price, 3), "metrics": m, "valuation": val,
            "rating": "Buy" if z > 1 else "Sell" if z < -1 else "Hold",
            "note": "Sovereign bonds carry no credit risk in the sim; value comes from the yield curve level and shape."}


def fundamentals_for(mkt, inst, tick: int) -> dict | None:
    k = inst.kind
    und = inst.underlying
    if k == "bond":
        return bond_fundamentals(mkt, inst, tick)
    if k == "etf":
        und = I.ETF_SERIES[inst.symbol]
    if k == "spot":
        und = inst.symbol
    if und in EQUITIES:
        return equity_fundamentals(mkt, und, tick)
    if und == "NIFTY":
        return index_fundamentals(mkt, tick)
    if und in ("USDINR", "EURINR", "GOLD", "SILVER", "CRUDE"):
        return macro_fundamentals(mkt, und, tick)
    return None


def summary(mkt, und: str, tick: int) -> dict:
    """Compact fundamental line for the screener."""
    if und in EQUITIES:
        d = equity_fundamentals(mkt, und, tick)
        m = {x["k"]: x["v"] for x in d["metrics"]}
        return {"pe": m["P/E (TTM)"], "dy": m["Dividend yield %"], "roe": m["ROE %"], "valuation": d["valuation"],
                "quality": d["quality_score"], "frating": d["rating"]}
    if und == "NIFTY":
        d = index_fundamentals(mkt, tick)
        m = {x["k"]: x["v"] for x in d["metrics"]}
        return {"pe": m["P/E (assumes flat earnings)"], "dy": m["Dividend yield %"], "valuation": d["valuation"], "frating": d["rating"]}
    d = macro_fundamentals(mkt, und, tick)
    return {"valuation": d["valuation"], "frating": d["rating"]}
