"""Instrument universe and symbol parsing. Symbols are self-describing, so no
instrument table has to be stored:

  RELIANCE                 cash equity           NIFTYBEES / GOLDETF / SILVERETF  ETFs
  GSEC10Y, TB91A ...       government bonds / T-bills (lot = Rs 10,000 face)
  NIFTYFUT-D21             futures expiring after 21 sim days
  NIFTY-C-25000-D21        European call (P for put)
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .config import COUPON_PERIOD_DAYS, FUT_CYCLE_DAYS, TICKS_PER_DAY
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
# futures underlyings: name, class, lot, margin %, half-spread bps, liquidity (Rs)
FUTURES = {
    "NIFTY": ("Nifty 50", "Index", 75, 0.11, 1.0, 5e8),
    "RELIANCE": ("Reliance", "Equity", 500, 0.18, 3.0, 5e7),
    "USDINR": ("USD/INR", "FX", 1000, 0.04, 0.5, 1e9),
    "EURINR": ("EUR/INR", "FX", 1000, 0.04, 1.0, 3e8),
    "GOLD": ("Gold (10g)", "Commodity", 10, 0.07, 1.5, 2e8),
    "SILVER": ("Silver (kg)", "Commodity", 5, 0.12, 2.5, 1e8),
    "CRUDE": ("Crude Oil (bbl)", "Commodity", 100, 0.15, 3.0, 1e8),
}
# options underlyings: lot
OPTIONS = {"NIFTY": 75, "RELIANCE": 500, "TCS": 175}
OPT_FEE_FLAT = 20.0
SPOTS = {"NIFTY": "Nifty 50 index", "USDINR": "USD/INR spot", "EURINR": "EUR/INR spot",
         "GOLD": "Gold spot (INR/10g)", "SILVER": "Silver spot (INR/kg)", "CRUDE": "Crude spot (INR/bbl)"}


@dataclass(frozen=True)
class Instrument:
    symbol: str
    kind: str                 # equity | etf | bond | future | option
    cls: str                  # asset class for the UI
    name: str
    underlying: str = ""
    lot: int = 1
    expiry_day: int | None = None
    strike: float | None = None
    is_call: bool | None = None
    coupon: float = 0.0
    maturity_day: int | None = None
    margin_pct: float = 0.0
    half_spread_bps: float = 3.0
    liq: float = 2e7
    fee_bps: float = 5.0
    flat_fee: float = 0.0

    @property
    def expiry_tick(self) -> int | None:
        d = self.expiry_day if self.kind in ("future", "option") else self.maturity_day
        return None if d is None else d * TICKS_PER_DAY - 1

    @property
    def cash_like(self) -> bool:      # long-only, fully paid
        return self.kind in ("equity", "etf", "bond")

    def settlements(self) -> list[tuple[int, str]]:
        """Scheduled cash events: (tick, type)."""
        if self.kind == "bond":
            ev = [(t, "coupon") for t in coupon_ticks(self.maturity_day)] if self.coupon > 0 else []
            ev.append((self.expiry_tick, "mature"))
            return ev
        if self.kind == "future":
            return [(self.expiry_tick, "fut_exp")]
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
        # strike grid step ~1% of the underlying's price at contest start
        self.step = {u: _nice_step(ref_prices[u] * 0.01) for u in OPTIONS}

    def fmt_strike(self, k: float) -> str:
        return str(int(k)) if abs(k - round(k)) < 1e-9 else f"{k:.2f}".rstrip("0")

    def parse(self, symbol: str) -> Instrument:
        s = symbol.strip().upper()
        if s in EQUITIES:
            n, sector = EQUITIES[s][0], EQUITIES[s][1]
            return Instrument(s, "equity", "Equity", n, s, 1, half_spread_bps=3.0, liq=2e7, fee_bps=5.0)
        if s in SPOTS:   # reference series (charts only, not tradable)
            return Instrument(s, "spot", "Reference", SPOTS[s], s, 1)
        if s in ETFS:
            return Instrument(s, "etf", ETFS[s][1], ETFS[s][0], s, 1, half_spread_bps=2.0, liq=1e8, fee_bps=3.0)
        if s in BONDS:
            n, c, m, cls = BONDS[s]
            return Instrument(s, "bond", cls, n, s, 100, coupon=c, maturity_day=m,
                              half_spread_bps=4.0, liq=5e8, fee_bps=2.0)
        if "FUT-D" in s:
            und, _, d = s.partition("FUT-D")
            if und in FUTURES and d.isdigit() and int(d) > 0 and int(d) % FUT_CYCLE_DAYS == 0:
                n, cls, lot, mg, hs, liq = FUTURES[und]
                return Instrument(s, "future", cls, f"{n} Futures", und, lot, expiry_day=int(d),
                                  margin_pct=mg, half_spread_bps=hs, liq=liq, fee_bps=2.0)
        parts = s.split("-")
        if len(parts) == 4 and parts[0] in OPTIONS and parts[1] in ("C", "P") and parts[3].startswith("D"):
            und, cp, ks, ds = parts
            try:
                k, d = float(ks), int(ds[1:])
            except ValueError:
                raise KeyError(symbol)
            stp = self.step[und]
            if d > 0 and d % FUT_CYCLE_DAYS == 0 and k > 0 and abs(k / stp - round(k / stp)) < 1e-6:
                return Instrument(s, "option", "Option", f"{und} {self.fmt_strike(k)} {'Call' if cp == 'C' else 'Put'}",
                                  und, OPTIONS[und], expiry_day=d, strike=k, is_call=(cp == "C"),
                                  margin_pct=0.15, half_spread_bps=0, liq=2e7, fee_bps=0, flat_fee=OPT_FEE_FLAT)
        raise KeyError(symbol)

    # ------------------------------------------------------------ listings
    @staticmethod
    def expiries(day: int, n: int = 2) -> list[int]:
        first = (day // FUT_CYCLE_DAYS + 1) * FUT_CYCLE_DAYS
        return [first + i * FUT_CYCLE_DAYS for i in range(n)]

    def listed(self, day: int) -> list[Instrument]:
        out = [self.parse(s) for s in EQUITIES]
        out += [self.parse(s) for s in ETFS]
        for s, (_, _, m, _) in BONDS.items():
            if m * TICKS_PER_DAY - 1 > day * TICKS_PER_DAY:
                out.append(self.parse(s))
        for e in self.expiries(day):
            out += [self.parse(f"{u}FUT-D{e}") for u in FUTURES]
        return out

    def chain_symbols(self, und: str, expiry: int, spot: float, width: int = 10) -> list[tuple[float, str, str]]:
        stp = self.step[und]
        atm = round(spot / stp) * stp
        rows = []
        for i in range(-width, width + 1):
            k = atm + i * stp
            if k > 0:
                ks = self.fmt_strike(k)
                rows.append((k, f"{und}-C-{ks}-D{expiry}", f"{und}-P-{ks}-D{expiry}"))
        return rows
