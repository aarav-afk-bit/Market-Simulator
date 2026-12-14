"""Instrument universe and symbol parsing. Symbols are self-describing, so no
instrument table has to be stored:

  RELIANCE, TCS ...         cash equities            NIFTYBEES / GOLDETF / SILVERETF   ETFs
  GSEC10Y, TB91A ...        government bonds / T-bills (lot = Rs 10,000 face)
  USDINR, GOLD, CRUDE ...   currencies & commodities traded directly at the spot price
  NIFTY-C-24500-D21         simple call (C) / put (P) options: underlying-type-strike-expiry day
  NIFTY                     index reference series (chart only - trade NIFTYBEES instead)
Everything is long-only and fully paid for in cash.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .config import OPT_CYCLE_DAYS, TICKS_PER_DAY
from .data import EQUITIES
from .pricing import coupon_ticks

ETFS = {
    "NIFTYBEES": ("Nifty 50 ETF", "Index"),
    "GOLDETF": ("Gold ETF (1/1000 of 10g)", "Commodity"),
    "SILVERETF": ("Silver ETF (1/1000 of kg)", "Commodity"),
}
# symbol -> (name, coupon %, maturity day, class)
BONDS = {
    "TB91A": ("91-day T-Bill A", 0.0, 63, "Bond"),
    "TB91B": ("91-day T-Bill B", 0.0, 126, "Bond"),
    "GSEC2Y": ("GOI 2-Year", 6.60, 504, "Bond"),
    "GSEC5Y": ("GOI 5-Year", 6.90, 1260, "Bond"),
    "GSEC10Y": ("GOI 10-Year", 7.10, 2520, "Bond"),
    "GSEC30Y": ("GOI 30-Year", 7.30, 7560, "Bond"),
}
# currencies & commodities: name, class, lot, half-spread bps, liquidity (Rs)
SPOTS = {
    "USDINR": ("USD/INR (per $1,000)", "FX", 1000, 1.0, 1e9),
    "EURINR": ("EUR/INR (per EUR 1,000)", "FX", 1000, 1.5, 3e8),
    "GOLD": ("Gold (per 10g)", "Commodity", 1, 2.0, 2e8),
    "SILVER": ("Silver (per kg)", "Commodity", 1, 3.0, 1e8),
    "CRUDE": ("Crude oil (per 10 barrels)", "Commodity", 10, 4.0, 1e8),
}
# options (basic: long calls/puts only): underlying -> lot
OPTIONS = {"NIFTY": 75, "RELIANCE": 500, "TCS": 175}
OPT_FEE = 20.0
REFS = {"NIFTY": "Nifty 50 index (reference)"}


@dataclass(frozen=True)
class Instrument:
    symbol: str
    kind: str                 # equity | etf | bond | spot | ref
    cls: str                  # asset class for the UI
    name: str
    underlying: str = ""
    lot: int = 1
    coupon: float = 0.0
    maturity_day: int | None = None
    half_spread_bps: float = 3.0
    liq: float = 2e7
    fee_bps: float = 5.0
    strike: float | None = None
    is_call: bool | None = None
    expiry_day: int | None = None
    flat_fee: float = 0.0

    @property
    def expiry_tick(self) -> int | None:
        d = self.expiry_day if self.kind == "option" else self.maturity_day
        return None if d is None else d * TICKS_PER_DAY - 1

    @property
    def tradable(self) -> bool:
        return self.kind != "ref"

    def settlements(self) -> list[tuple[int, str]]:
        """Scheduled cash events: (tick, type)."""
        if self.kind == "bond":
            ev = [(t, "coupon") for t in coupon_ticks(self.maturity_day)] if self.coupon > 0 else []
            ev.append((self.expiry_tick, "mature"))
            return ev
        if self.kind == "option":
            return [(self.expiry_tick, "opt_exp")]
        return []


def _nice_step(x: float) -> float:
    exp = math.floor(math.log10(x))
    base = x / 10 ** exp
    for m in (1, 2, 2.5, 5, 10):
        if base <= m * 1.0001:
            return m * 10 ** exp
    return 10 ** (exp + 1)


class Universe:
    def __init__(self, ref_prices: dict[str, float]):
        self.step = {u: _nice_step(ref_prices[u] * 0.02) for u in OPTIONS}      # strikes ~2% apart

    @staticmethod
    def fmt_strike(k: float) -> str:
        return str(int(k)) if abs(k - round(k)) < 1e-9 else f"{k:.2f}".rstrip("0")

    @staticmethod
    def expiries(day: int, n: int = 2) -> list[int]:
        first = (day // OPT_CYCLE_DAYS + 1) * OPT_CYCLE_DAYS
        return [first + i * OPT_CYCLE_DAYS for i in range(n)]

    def chain_symbols(self, und: str, expiry: int, spot: float, width: int = 5):
        stp = self.step[und]
        atm = round(spot / stp) * stp
        rows = []
        for i in range(-width, width + 1):
            k = atm + i * stp
            if k > 0:
                ks = self.fmt_strike(k)
                rows.append((k, f"{und}-C-{ks}-D{expiry}", f"{und}-P-{ks}-D{expiry}"))
        return rows

    def parse(self, symbol: str) -> Instrument:
        s = symbol.strip().upper()
        if s in EQUITIES:
            return Instrument(s, "equity", "Equity", EQUITIES[s][0], s, 1, half_spread_bps=3.0, liq=2e7, fee_bps=5.0)
        if s in ETFS:
            return Instrument(s, "etf", ETFS[s][1], ETFS[s][0], s, 1, half_spread_bps=2.0, liq=1e8, fee_bps=3.0)
        if s in BONDS:
            n, c, m, cls = BONDS[s]
            return Instrument(s, "bond", cls, n, s, 100, coupon=c, maturity_day=m, half_spread_bps=4.0, liq=5e8, fee_bps=2.0)
        if s in SPOTS:
            n, cls, lot, hs, liq = SPOTS[s]
            return Instrument(s, "spot", cls, n, s, lot, half_spread_bps=hs, liq=liq, fee_bps=2.0)
        parts = s.split("-")
        if len(parts) == 4 and parts[0] in OPTIONS and parts[1] in ("C", "P") and parts[3].startswith("D"):
            try:
                k, d = float(parts[2]), int(parts[3][1:])
            except ValueError:
                raise KeyError(symbol)
            stp = self.step[parts[0]]
            if d > 0 and d % OPT_CYCLE_DAYS == 0 and k > 0 and abs(k / stp - round(k / stp)) < 1e-6:
                cp = parts[1] == "C"
                return Instrument(s, "option", "Option", f"{parts[0]} {self.fmt_strike(k)} {'Call' if cp else 'Put'} (D{d})",
                                  parts[0], OPTIONS[parts[0]], strike=k, is_call=cp, expiry_day=d, flat_fee=OPT_FEE)
        if s in REFS:
            return Instrument(s, "ref", "Reference", REFS[s], s, 1)
        raise KeyError(symbol)

    def listed(self, day: int) -> list[Instrument]:
        out = [self.parse(s) for s in EQUITIES] + [self.parse(s) for s in ETFS]
        out += [self.parse(s) for s, (_, _, m, _) in BONDS.items() if m * TICKS_PER_DAY - 1 > day * TICKS_PER_DAY]
        out += [self.parse(s) for s in SPOTS]
        return out
