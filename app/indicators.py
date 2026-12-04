"""Technical indicators on daily bars.

Bars = real pre-contest history (so SMA200 etc. work from day one) + the closes of
already-completed contest days (including any news shocks) + one *live* bar equal to
the current price. Everything is computed from data available at the requested tick
only - there is no look-ahead, which also makes algo decisions reproducible.

ATR, Stochastic and Donchian channels use closing prices only (the simulator has no
daily high/low for historical days), and are labelled accordingly.
"""
from __future__ import annotations

import math

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .config import TICKS_PER_DAY
from .data import EQUITIES
from .instruments import Instrument

SERIES = ["NIFTY", *EQUITIES, "USDINR", "EURINR", "GOLD", "SILVER", "CRUDE", "Y3M", "Y10"]
ETF_SERIES = {"NIFTYBEES": "NIFTY", "GOLDETF": "GOLD", "SILVERETF": "SILVER"}
MAX_BARS = 700          # enough for SMA200 / EMA convergence, keeps loops cheap

INDICATORS = {
    "PRICE": "Last price", "SMA20": "Simple moving average, 20 bars", "SMA50": "Simple moving average, 50 bars",
    "SMA200": "Simple moving average, 200 bars", "EMA12": "Exponential MA, 12 bars", "EMA26": "Exponential MA, 26 bars",
    "RSI14": "Relative Strength Index (Wilder, 14)", "MACD": "MACD line (EMA12 - EMA26)",
    "MACD_SIGNAL": "MACD signal (EMA9 of MACD)", "MACD_HIST": "MACD histogram",
    "BB_MID": "Bollinger middle (SMA20)", "BB_UPPER": "Bollinger upper (+2 sd)", "BB_LOWER": "Bollinger lower (-2 sd)",
    "PCT_B": "Bollinger %B (0 = lower band, 1 = upper band)", "ATR14": "Average true range, close-to-close, 14",
    "ROC10": "Rate of change over 10 bars (%)", "STOCH14": "Stochastic %K on closes, 14",
    "HIGH20": "Highest close of the previous 20 bars", "LOW20": "Lowest close of the previous 20 bars",
    "VOL20": "Annualised volatility over 20 bars (%)",
}
OPS = (">", "<", ">=", "<=", "crosses_above", "crosses_below")


# ----------------------------------------------------------------------- series
_HIST: dict[str, np.ndarray] = {}
_CLOSE: dict[tuple[str, int], float] = {}


def clear_cache():
    _CLOSE.clear()


def series_name(inst: Instrument) -> tuple[str | None, str]:
    """Which price/yield series the indicators of an instrument are computed on."""
    if inst.kind in ("equity", "spot"):
        return inst.symbol, ""
    if inst.kind == "etf":
        return ETF_SERIES[inst.symbol], f"{inst.symbol} tracks {ETF_SERIES[inst.symbol]}; indicators are on the tracked series."
    if inst.kind in ("future", "option"):
        return inst.underlying, f"Indicators are on the underlying ({inst.underlying})."
    if inst.kind == "bond":
        name = "Y3M" if inst.maturity_day <= 252 else "Y10"
        return name, "Indicators are on the government bond YIELD - a falling yield means a rising bond price."
    return None, ""


def _hist(engine, name: str) -> np.ndarray:
    key = f"{id(engine)}:{name}"
    if key not in _HIST:
        d, n = engine.data.series, engine.start + 1
        if name in d:
            arr = d[name][:n].astype(float)
        elif name == "GOLD":
            arr = d["XAUUSD"][:n] * d["USDINR"][:n] / 31.1035 * 10
        elif name == "SILVER":
            arr = d["XAGUSD"][:n] * d["USDINR"][:n] / 31.1035 * 1000
        elif name == "CRUDE":
            arr = d["WTI"][:n] * d["USDINR"][:n]
        else:
            raise KeyError(name)
        _HIST[key] = np.asarray(arr, dtype=float)
    return _HIST[key]


def level(mkt, name: str, tick: int) -> float:
    return mkt.spot(name, tick) if name in ("GOLD", "SILVER", "CRUDE") else mkt.lvl(name, tick)


def bars(mkt, name: str, tick: int) -> np.ndarray:
    """Daily closes available at `tick` (+ a live bar when mid-day)."""
    eng = mkt.e
    day = min(max(tick, 0) // TICKS_PER_DAY, eng.max_days)
    done = []
    for k in range(day):
        key = (name, k)
        if key not in _CLOSE:
            _CLOSE[key] = level(mkt, name, min((k + 1) * TICKS_PER_DAY, eng.max_tick))
        done.append(_CLOSE[key])
    parts = [_hist(eng, name), np.array(done, dtype=float)]
    if tick % TICKS_PER_DAY != 0:
        parts.append(np.array([level(mkt, name, tick)]))
    return np.concatenate(parts)


# ----------------------------------------------------------------------- maths
def _roll(a, n, fn):
    out = np.full(len(a), np.nan)
    if len(a) >= n:
        out[n - 1:] = fn(sliding_window_view(a, n), axis=1)
    return out


def sma(a, n):
    return _roll(a, n, np.mean)


def ema(a, n):
    out = np.full(len(a), np.nan)
    if len(a) < n:
        return out
    alpha = 2.0 / (n + 1)
    out[n - 1] = a[:n].mean()
    for i in range(n, len(a)):
        out[i] = alpha * a[i] + (1 - alpha) * out[i - 1]
    return out


def rsi(a, n=14):
    out = np.full(len(a), np.nan)
    if len(a) <= n:
        return out
    d = np.diff(a)
    gain, loss = np.maximum(d, 0.0), np.maximum(-d, 0.0)
    ag, al = gain[:n].mean(), loss[:n].mean()
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n, len(d)):
        ag = (ag * (n - 1) + gain[i]) / n
        al = (al * (n - 1) + loss[i]) / n
        out[i + 1] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def _prior_window(a, n, fn):
    out = np.full(len(a), np.nan)
    if len(a) > n:
        out[n:] = fn(sliding_window_view(a, n)[: len(a) - n], axis=1)
    return out


def compute_all(a: np.ndarray, is_price: bool = True) -> dict[str, np.ndarray]:
    a = np.asarray(a[-MAX_BARS:], dtype=float)
    n = len(a)
    out = {"PRICE": a}
    for k in (20, 50, 200):
        out[f"SMA{k}"] = sma(a, k)
    e12, e26 = ema(a, 12), ema(a, 26)
    out["EMA12"], out["EMA26"] = e12, e26
    macd = e12 - e26
    sig = np.full(n, np.nan)
    valid = np.where(~np.isnan(macd))[0]
    if len(valid):
        sig[valid[0]:] = ema(macd[valid[0]:], 9)
    out["MACD"], out["MACD_SIGNAL"], out["MACD_HIST"] = macd, sig, macd - sig
    out["RSI14"] = rsi(a, 14)
    mid, sd = sma(a, 20), _roll(a, 20, np.std)
    out["BB_MID"], out["BB_UPPER"], out["BB_LOWER"] = mid, mid + 2 * sd, mid - 2 * sd
    width = (mid + 2 * sd) - (mid - 2 * sd)
    with np.errstate(divide="ignore", invalid="ignore"):
        out["PCT_B"] = np.where(width > 0, (a - (mid - 2 * sd)) / width, np.nan)
    diff = np.concatenate([[np.nan], np.diff(a)])
    out["ATR14"] = _roll(np.abs(diff[1:]), 14, np.mean)[: n - 1] if n > 15 else np.full(n - 1, np.nan)
    out["ATR14"] = np.concatenate([[np.nan], out["ATR14"]])
    lo14, hi14 = _roll(a, 14, np.min), _roll(a, 14, np.max)
    with np.errstate(divide="ignore", invalid="ignore"):
        out["STOCH14"] = np.where(hi14 > lo14, (a - lo14) / (hi14 - lo14) * 100, np.nan)
    roc = np.full(n, np.nan)
    if n > 10:
        roc[10:] = (a[10:] / a[:-10] - 1) * 100 if is_price else (a[10:] - a[:-10])
    out["ROC10"] = roc
    out["HIGH20"], out["LOW20"] = _prior_window(a, 20, np.max), _prior_window(a, 20, np.min)
    r = np.diff(np.log(a)) if is_price else np.diff(a)
    v = _roll(r, 20, np.std) * math.sqrt(252) * (100 if is_price else 1)
    out["VOL20"] = np.concatenate([[np.nan], v])
    return out


def _v(arr, back=1):
    """Value `back` bars from the end (1 = latest); None if unavailable."""
    if len(arr) < back:
        return None
    x = float(arr[-back])
    return None if math.isnan(x) else x


# ----------------------------------------------------------------------- rules
def _operand(arrs, x, back):
    if isinstance(x, (int, float)):
        return float(x)
    return _v(arrs[x], back)


def eval_condition(arrs, cond: dict) -> tuple[bool, float | None, float | None]:
    """Evaluate one {l, op, r} condition on the latest bar. Returns (result, left, right)."""
    l, r, op = cond["l"], cond["r"], cond["op"]
    lv, rv = _operand(arrs, l, 1), _operand(arrs, r, 1)
    if lv is None or rv is None:
        return False, lv, rv
    if op == ">":
        return lv > rv, lv, rv
    if op == "<":
        return lv < rv, lv, rv
    if op == ">=":
        return lv >= rv, lv, rv
    if op == "<=":
        return lv <= rv, lv, rv
    lp, rp = _operand(arrs, l, 2), _operand(arrs, r, 2)
    if lp is None or rp is None:
        return False, lv, rv
    if op == "crosses_above":
        return lp <= rp and lv > rv, lv, rv
    return lp >= rp and lv < rv, lv, rv          # crosses_below


def validate_conditions(conds) -> list[dict]:
    if not isinstance(conds, list) or len(conds) > 6:
        raise ValueError("Rules must be a list of at most 6 conditions")
    clean = []
    for c in conds:
        if not isinstance(c, dict) or c.get("op") not in OPS:
            raise ValueError("Each condition needs an operator from: " + ", ".join(OPS))
        item = {"op": c["op"]}
        for side in ("l", "r"):
            x = c.get(side)
            if isinstance(x, bool) or x is None:
                raise ValueError("Bad condition operand")
            if isinstance(x, (int, float)):
                if not math.isfinite(x):
                    raise ValueError("Bad number in condition")
                item[side] = float(x)
            elif isinstance(x, str) and x.upper() in INDICATORS:
                item[side] = x.upper()
            else:
                raise ValueError(f"Unknown indicator '{x}'")
        if not isinstance(item["l"], str) and not isinstance(item["r"], str):
            raise ValueError("A condition must reference at least one indicator")
        clean.append(item)
    return clean


# ----------------------------------------------------------------------- snapshot
def _sig(name, value, signal, note):
    return {"name": name, "value": None if value is None else round(value, 3), "signal": signal, "note": note}


def snapshot(mkt, name: str, tick: int) -> dict:
    a = bars(mkt, name, tick)
    is_price = mkt.e.data.kind.get(name, "price") == "price" if name in mkt.e.data.kind else True
    arrs = compute_all(a, is_price)
    last = {k: _v(v) for k, v in arrs.items()}
    px = last["PRICE"]
    sg = []

    def vs(label, key):
        m = last[key]
        if m is None:
            return
        sg.append(_sig(f"Price vs {label}", m, 1 if px > m else -1, f"{(px / m - 1) * 100:+.1f}% from {label}"))
    for lab, key in (("SMA20", "SMA20"), ("SMA50", "SMA50"), ("SMA200", "SMA200")):
        vs(lab, key)
    if last["SMA50"] is not None and last["SMA200"] is not None:
        gc = last["SMA50"] > last["SMA200"]
        sg.append(_sig("SMA50 vs SMA200", last["SMA50"] - last["SMA200"], 1 if gc else -1,
                       "Golden-cross regime" if gc else "Death-cross regime"))
    if last["EMA12"] is not None and last["EMA26"] is not None:
        sg.append(_sig("EMA12 vs EMA26", last["EMA12"] - last["EMA26"], 1 if last["EMA12"] > last["EMA26"] else -1, "Short-term trend"))
    if last["RSI14"] is not None:
        r = last["RSI14"]
        sg.append(_sig("RSI14", r, 1 if r < 30 else -1 if r > 70 else 0,
                       "Oversold" if r < 30 else "Overbought" if r > 70 else "Neutral zone"))
    if last["MACD_HIST"] is not None:
        h = last["MACD_HIST"]
        sg.append(_sig("MACD histogram", h, 1 if h > 0 else -1, "MACD above signal" if h > 0 else "MACD below signal"))
    if last["STOCH14"] is not None:
        k = last["STOCH14"]
        sg.append(_sig("Stochastic %K", k, 1 if k < 20 else -1 if k > 80 else 0,
                       "Oversold" if k < 20 else "Overbought" if k > 80 else "Neutral zone"))
    if last["PCT_B"] is not None:
        b = last["PCT_B"]
        sg.append(_sig("Bollinger %B", b, 1 if b < 0 else -1 if b > 1 else 0,
                       "Below lower band" if b < 0 else "Above upper band" if b > 1 else "Inside bands"))
    if last["ROC10"] is not None:
        sg.append(_sig("ROC10", last["ROC10"], 1 if last["ROC10"] > 0 else -1, "Positive momentum" if last["ROC10"] > 0 else "Negative momentum"))
    if last["HIGH20"] is not None and last["LOW20"] is not None:
        up, dn = px > last["HIGH20"], px < last["LOW20"]
        sg.append(_sig("20-bar breakout", px, 1 if up else -1 if dn else 0,
                       "Breaking out above range" if up else "Breaking down below range" if dn else "Inside 20-bar range"))
    score = sum(s["signal"] for s in sg) / len(sg) if sg else 0.0
    rating = "Buy" if score >= 0.4 else "Sell" if score <= -0.4 else "Neutral"

    def ret(n):
        return round((a[-1] / a[-1 - n] - 1) * 100, 2) if is_price and len(a) > n else (round(a[-1] - a[-1 - n], 3) if len(a) > n else None)
    w = a[-252:]
    rng = {"high": round(float(w.max()), 4), "low": round(float(w.min()), 4),
           "from_high_pct": round((px / w.max() - 1) * 100, 2) if is_price else None,
           "from_low_pct": round((px / w.min() - 1) * 100, 2) if is_price else None}
    return {"series": name, "price": round(px, 4), "indicators": {k: (None if v is None else round(v, 4)) for k, v in last.items()},
            "signals": sg, "score": round(score, 3), "rating": rating,
            "returns": {"1D": ret(1), "1M": ret(21), "3M": ret(63), "6M": ret(126), "1Y": ret(252)},
            "range52": rng, "is_yield": not is_price, "bars": len(a)}


def daily_chart(mkt, name: str, tick: int, n: int = 250) -> dict:
    a = bars(mkt, name, tick)
    arrs = compute_all(a, True)
    tail = lambda k: [None if math.isnan(x) else round(float(x), 4) for x in arrs[k][-n:]]
    return {"series": name, "n": min(n, len(arrs["PRICE"])), "close": tail("PRICE"), "sma20": tail("SMA20"), "sma50": tail("SMA50"),
            "bb_upper": tail("BB_UPPER"), "bb_lower": tail("BB_LOWER"), "rsi": tail("RSI14")}
