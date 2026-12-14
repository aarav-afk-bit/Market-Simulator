"""Market: ties engine + instruments + pricing into quotes, execution prices, charts."""
from __future__ import annotations

from . import pricing
from .config import IMPACT_BPS_PER_UNIT_LIQ, MAX_IMPACT, TICKS_PER_DAY
from .engine import Engine
from .instruments import Instrument, Universe


class Market:
    def __init__(self, engine: Engine, events: list[dict] | None = None):
        self.e = engine
        self.events = events or []
        self.uni = Universe()

    def with_events(self, events: list[dict]) -> "Market":
        m = object.__new__(Market)
        m.e, m.events, m.uni = self.e, events, self.uni
        return m

    # --------------------------------------------------------------- spots
    def lvl(self, name: str, tick: int) -> float:
        return self.e.level(name, tick, self.events)

    def spot(self, und: str, tick: int) -> float:
        if und in ("NIFTY", "USDINR", "EURINR", "RELIANCE", "TCS"):
            return self.lvl(und, tick)
        usd = self.lvl("USDINR", tick)
        if und == "GOLD":
            return self.lvl("XAUUSD", tick) * usd / 31.1035 * 10          # INR / 10g
        if und == "SILVER":
            return self.lvl("XAGUSD", tick) * usd / 31.1035 * 1000        # INR / kg
        if und == "CRUDE":
            return self.lvl("WTI", tick) * usd                            # INR / bbl
        raise KeyError(und)

    def curve(self, tick: int) -> dict:
        y3, y10 = self.lvl("Y3M", tick), self.lvl("Y10", tick)
        tenors = [0.25, 0.5, 1, 2, 3, 5, 7, 10, 15, 20, 30]
        return {"y3m": y3, "y10": y10,
                "points": [{"tenor": t, "yield": round(pricing.curve_yield(t, y3, y10), 4)} for t in tenors]}

    # --------------------------------------------------------------- prices
    def mid(self, inst: Instrument, tick: int) -> float:
        k = inst.kind
        if k in ("spot", "ref"):
            return self.spot(inst.underlying, tick)
        if k == "equity":
            return self.lvl(inst.symbol, tick)
        if k == "etf":
            if inst.symbol == "NIFTYBEES":
                return self.lvl("NIFTY", tick) / 100.0
            return self.spot("GOLD" if inst.symbol == "GOLDETF" else "SILVER", tick) / 1000.0
        return pricing.bond_price(tick, inst.coupon, inst.maturity_day, self.lvl("Y3M", tick), self.lvl("Y10", tick))

    def half_spread(self, inst: Instrument, mid: float) -> float:
        return mid * inst.half_spread_bps / 1e4

    def quote(self, inst: Instrument, tick: int) -> dict:
        mid = self.mid(inst, tick)
        hs = self.half_spread(inst, mid)
        day = tick // TICKS_PER_DAY
        ref = self.mid(inst, day * TICKS_PER_DAY) if tick > day * TICKS_PER_DAY or day > 0 else mid
        chg = (mid / ref - 1) * 100 if ref else 0.0
        return {"symbol": inst.symbol, "name": inst.name, "kind": inst.kind, "cls": inst.cls,
                "lot": inst.lot, "mid": round(mid, 4), "bid": round(max(mid - hs, 0.05), 2),
                "ask": round(mid + hs, 2), "chg_pct": round(chg, 3), "maturity_day": inst.maturity_day}

    def exec_price(self, inst: Instrument, tick: int, side: int, qty: int) -> float:
        """Market-order fill: cross the spread + size-dependent impact."""
        mid = self.mid(inst, tick)
        hs = self.half_spread(inst, mid)
        notional = qty * inst.lot * mid
        impact = min(MAX_IMPACT, IMPACT_BPS_PER_UNIT_LIQ / 1e4 * notional / inst.liq)
        return round(max(mid + side * (hs + impact * mid), 0.05), 2)

    def fee(self, inst: Instrument, qty: int, price: float) -> float:
        return round(max(5.0, qty * inst.lot * price * inst.fee_bps / 1e4), 2)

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
