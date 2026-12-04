"""Market: ties engine + instruments + pricing into quotes, execution prices, charts."""
from __future__ import annotations

import math

from . import pricing
from .config import (EUR_RATE, IMPACT_BPS_PER_UNIT_LIQ, MAX_IMPACT, TICKS_PER_DAY, TICKS_PER_YEAR, USD_RATE)
from .engine import Engine, target_matches
from .indicators import ETF_SERIES
from .instruments import FUTURES, Instrument, Universe

# futures/option underlying -> engine names used to build the spot
BASE = {"NIFTY": "NIFTY", "RELIANCE": "RELIANCE", "TCS": "TCS", "USDINR": "USDINR", "EURINR": "EURINR"}


class Market:
    def __init__(self, engine: Engine, events: list[dict] | None = None):
        self.e = engine
        self.events = events or []
        ref = {u: engine.raw(u, 0) for u in ("NIFTY", "RELIANCE", "TCS")}
        self.uni = Universe(ref)

    def with_events(self, events: list[dict]) -> "Market":
        m = object.__new__(Market)
        m.e, m.events, m.uni = self.e, events, self.uni
        return m

    # --------------------------------------------------------------- spots
    def lvl(self, name: str, tick: int) -> float:
        return self.e.level(name, tick, self.events)

    def spot(self, und: str, tick: int) -> float:
        if und in BASE:
            return self.lvl(und, tick)
        usd = self.lvl("USDINR", tick)
        if und == "GOLD":
            return self.lvl("XAUUSD", tick) * usd / 31.1035 * 10          # INR / 10g
        if und == "SILVER":
            return self.lvl("XAGUSD", tick) * usd / 31.1035 * 1000        # INR / kg
        if und == "CRUDE":
            return self.lvl("WTI", tick) * usd                            # INR / bbl
        raise KeyError(und)

    def rate(self, tick: int) -> float:
        return max(self.lvl("Y3M", tick) / 100.0, 0.001)

    def carry(self, und: str, r: float) -> float:
        return {"NIFTY": r - 0.013, "RELIANCE": r - 0.004, "TCS": r - 0.012,
                "USDINR": r - USD_RATE, "EURINR": r - EUR_RATE,
                "GOLD": r + 0.008, "SILVER": r + 0.010, "CRUDE": r - 0.020}[und]

    def forward(self, und: str, tick: int, expiry_tick: int) -> float:
        r = self.rate(tick)
        T = max(expiry_tick - tick, 0) / TICKS_PER_YEAR
        return self.spot(und, tick) * math.exp(self.carry(und, r) * T)

    # --------------------------------------------------------- derived data
    def curve(self, tick: int) -> dict:
        y3, y10 = self.lvl("Y3M", tick), self.lvl("Y10", tick)
        tenors = [0.25, 0.5, 1, 2, 3, 5, 7, 10, 15, 20, 30]
        return {"y3m": y3, "y10": y10,
                "points": [{"tenor": t, "yield": round(pricing.curve_yield(t, y3, y10), 4)} for t in tenors]}

    def iv(self, und: str, tick: int, K: float, F: float) -> float:
        base_name = BASE[und]
        # implied vol = realised (EWMA) vol + variance risk premium, floored at 10%
        base = max(self.e.annual_vol(base_name, tick) * 1.15 + 0.02, 0.10)
        bump = 0.0
        for ev in self.events:
            if ev["tick"] <= tick and target_matches(ev["target"], base_name):
                bump += 4.0 * abs(ev["shock"]) * math.exp(-(tick - ev["tick"]) / (3 * TICKS_PER_DAY))
        m = max(min(math.log(K / F), 0.3), -0.3)
        iv = (base + min(bump, 0.5)) * (1 - 0.6 * m + 2.0 * m * m)
        return min(max(iv, 0.08), 1.5)

    def option_calc(self, inst: Instrument, tick: int) -> dict:
        und = inst.underlying
        et = inst.expiry_tick
        S = self.spot(und, tick)
        F = self.forward(und, tick, et)
        T = max(et - tick, 0) / TICKS_PER_YEAR
        r = self.rate(tick)
        iv = self.iv(und, tick, inst.strike, F)
        g = pricing.greeks(S, F, inst.strike, T, r, iv, inst.is_call)
        g["price"] = max(g["price"], 0.05)
        g.update(iv=iv, spot=S, forward=F)
        return g

    def mid(self, inst: Instrument, tick: int) -> float:
        k = inst.kind
        if k == "spot":
            return self.spot(inst.underlying, tick)
        if k == "equity":
            return self.lvl(inst.symbol, tick)
        if k == "etf":
            if inst.symbol == "NIFTYBEES":
                return self.lvl("NIFTY", tick) / 100.0
            return self.spot("GOLD" if inst.symbol == "GOLDETF" else "SILVER", tick) / 1000.0
        if k == "bond":
            return pricing.bond_price(tick, inst.coupon, inst.maturity_day, self.lvl("Y3M", tick), self.lvl("Y10", tick))
        if k == "future":
            return self.forward(inst.underlying, tick, inst.expiry_tick)
        return self.option_calc(inst, tick)["price"]

    def half_spread(self, inst: Instrument, mid: float) -> float:
        if inst.kind == "option":
            return max(0.05, 0.015 * mid)
        return mid * inst.half_spread_bps / 1e4

    def quote(self, inst: Instrument, tick: int) -> dict:
        mid = self.mid(inst, tick)
        hs = self.half_spread(inst, mid)
        day = tick // TICKS_PER_DAY
        ref = self.mid(inst, day * TICKS_PER_DAY) if tick > day * TICKS_PER_DAY or day > 0 else mid
        chg = (mid / ref - 1) * 100 if ref else 0.0
        return {"symbol": inst.symbol, "name": inst.name, "kind": inst.kind, "cls": inst.cls,
                "lot": inst.lot, "mid": round(mid, 4), "bid": round(max(mid - hs, 0.05), 2),
                "ask": round(mid + hs, 2), "chg_pct": round(chg, 3),
                "expiry_day": inst.expiry_day or inst.maturity_day,
                "und": inst.symbol if inst.kind == "equity" else ETF_SERIES.get(inst.symbol) if inst.kind == "etf"
                else inst.underlying if inst.kind == "future" else None}

    def exec_price(self, inst: Instrument, tick: int, side: int, qty: int) -> float:
        """Market-order fill: cross the spread + size-dependent impact."""
        mid = self.mid(inst, tick)
        hs = self.half_spread(inst, mid)
        notional = qty * inst.lot * mid
        impact = min(MAX_IMPACT, IMPACT_BPS_PER_UNIT_LIQ / 1e4 * notional / inst.liq)
        px = mid + side * (hs + impact * mid)
        return round(max(px, 0.05), 2)

    def fee(self, inst: Instrument, qty: int, price: float) -> float:
        if inst.flat_fee:
            return inst.flat_fee
        return round(max(5.0, qty * inst.lot * price * inst.fee_bps / 1e4), 2)

    # ----------------------------------------------------- margin & marking
    def margin(self, inst: Instrument, qty_signed: int, tick: int, mid: float) -> float:
        if inst.kind == "future":
            return abs(qty_signed) * inst.lot * mid * inst.margin_pct
        if inst.kind == "option" and qty_signed < 0:
            S = self.spot(inst.underlying, tick)
            otm = max(inst.strike - S, 0) if inst.is_call else max(S - inst.strike, 0)
            per = max(0.15 * S - otm, 0.05 * S)
            return abs(qty_signed) * inst.lot * per
        return 0.0

    def settle_value(self, inst: Instrument, tick: int) -> float:
        """Settlement price/intrinsic at the instrument's expiry tick."""
        S = self.spot(inst.underlying, tick)
        if inst.kind == "future":
            return S
        return max(S - inst.strike, 0.0) if inst.is_call else max(inst.strike - S, 0.0)

    # ---------------------------------------------------------------- charts
    def history(self, inst: Instrument, tick: int, span: int, points: int = 160) -> list[dict]:
        step = max(1, span // points)
        start = max(0, tick - span)
        first = tick - ((tick - start) // step) * step
        out = []
        for t in range(first, tick + 1, step):
            if inst.expiry_tick is not None and t >= inst.expiry_tick:
                break
            out.append({"t": t, "p": round(self.mid(inst, t), 4)})
        return out
