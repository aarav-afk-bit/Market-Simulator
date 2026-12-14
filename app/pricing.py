"""Pure pricing maths: yield curve and bond prices."""
from __future__ import annotations

import math

from .config import COUPON_PERIOD_DAYS, TICKS_PER_DAY, TICKS_PER_YEAR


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
