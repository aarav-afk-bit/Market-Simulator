"""Pure pricing maths: Black-76 options on a forward, Greeks, bonds, yield curve."""
from __future__ import annotations

import math

from .config import COUPON_PERIOD_DAYS, TICKS_PER_DAY, TICKS_PER_YEAR


def ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def npdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def black(F: float, K: float, T: float, r: float, sigma: float, call: bool) -> float:
    """European option on forward F (cash-settled). Equivalent to Black-Scholes with
    F = S*exp((r-q)T)."""
    df = math.exp(-r * max(T, 0.0))
    if T <= 1e-9 or sigma <= 1e-9:
        return df * (max(F - K, 0.0) if call else max(K - F, 0.0))
    sd = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    if call:
        return df * (F * ncdf(d1) - K * ncdf(d2))
    return df * (K * ncdf(-d2) - F * ncdf(-d1))


def greeks(S: float, F: float, K: float, T: float, r: float, sigma: float, call: bool) -> dict:
    """delta/gamma w.r.t. spot, vega per 1 vol point, theta per calendar-trading day."""
    price = black(F, K, T, r, sigma, call)
    if T <= 1e-9 or sigma <= 1e-9:
        itm = (F > K) if call else (F < K)
        return {"price": price, "delta": (1.0 if call else -1.0) * float(itm), "gamma": 0.0, "vega": 0.0, "theta": 0.0}
    df = math.exp(-r * T)
    sd = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * sd * sd) / sd
    fs = F / S
    delta = df * (ncdf(d1) if call else ncdf(d1) - 1.0) * fs
    gamma = df * npdf(d1) / (F * sd) * fs * fs
    vega = df * F * npdf(d1) * math.sqrt(T) / 100.0
    theta = black(F, K, max(T - 1 / 252, 0.0), r, sigma, call) - price
    return {"price": price, "delta": delta, "gamma": gamma, "vega": vega, "theta": theta}


def curve_yield(tau_years: float, y3m: float, y10: float) -> float:
    """Two-factor (short rate, 10Y) curve with a concave Nelson-Siegel-like shape.
    Inputs/outputs in percent."""
    t = max(tau_years, 0.25)
    h = (1 - math.exp(-(t - 0.25) / 3.0)) / (1 - math.exp(-(10 - 0.25) / 3.0))
    return y3m + (y10 - y3m) * h


def coupon_ticks(maturity_day: int) -> list[int]:
    out, d = [], maturity_day
    while d > 0:
        out.append(d * TICKS_PER_DAY - 1)
        d -= COUPON_PERIOD_DAYS
    return sorted(out)


def bond_price(tick: int, coupon: float, maturity_day: int, y3m: float, y10: float) -> float:
    """Dirty price per 100 face, semi-annual compounding off the curve."""
    mat = maturity_day * TICKS_PER_DAY - 1
    if tick >= mat:
        return 100.0
    rem = (mat - tick) / TICKS_PER_YEAR
    y = curve_yield(rem, y3m, y10) / 100.0
    pv = 100.0 / (1 + y / 2) ** (2 * rem)
    if coupon > 0:
        for ct in coupon_ticks(maturity_day):
            if ct > tick:
                pv += (coupon / 2) / (1 + y / 2) ** (2 * (ct - tick) / TICKS_PER_YEAR)
    return pv


def bond_risk(tick: int, coupon: float, maturity_day: int, y3m: float, y10: float) -> dict:
    """Modified duration & convexity by bumping the whole curve +-1bp."""
    p0 = bond_price(tick, coupon, maturity_day, y3m, y10)
    pu = bond_price(tick, coupon, maturity_day, y3m + 0.01, y10 + 0.01)
    pd = bond_price(tick, coupon, maturity_day, y3m - 0.01, y10 - 0.01)
    dur = (pd - pu) / (2 * p0 * 0.0001)
    conv = (pu + pd - 2 * p0) / (p0 * 0.0001 ** 2)
    return {"mod_duration": dur, "convexity": conv, "dv01_per_100": (pd - pu) / 2}
