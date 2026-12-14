"""Pure pricing maths: yield curve and bond prices."""
from __future__ import annotations

import math


from .config import COUPON_PERIOD_DAYS, TICKS_PER_DAY, TICKS_PER_YEAR


def ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def black(F: float, K: float, T: float, r: float, sigma: float, call: bool) -> float:
    """European option on forward F (cash-settled); equals Black-Scholes with F = S*exp(rT)."""
    df = math.exp(-r * max(T, 0.0))
    if T <= 1e-9 or sigma <= 1e-9:
        return df * (max(F - K, 0.0) if call else max(K - F, 0.0))
    sd = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    if call:
        return df * (F * ncdf(d1) - K * ncdf(d2))
    return df * (K * ncdf(-d2) - F * ncdf(-d1))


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
