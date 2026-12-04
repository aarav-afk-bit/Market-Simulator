"""Portfolio accounting. A portfolio is a pure function of the trade list and the
current tick (coupons, maturities, futures MTM and option/futures expiries are all
derived from the ledger), so nothing but trades has to be stored."""
from __future__ import annotations

from .market import Market


ETF_GROUP = {"NIFTYBEES": "NIFTY", "GOLDETF": "GOLD", "SILVERETF": "SILVER"}


def group_of(inst) -> str:
    """Concentration group: stock + its futures + options on it count together; ETFs join the
    index/commodity they track; each bond issue is its own group."""
    if inst.kind == "etf":
        return ETF_GROUP[inst.symbol]
    if inst.kind in ("future", "option"):
        return inst.underlying
    return inst.symbol


class Pos:
    __slots__ = ("qty", "avg")

    def __init__(self):
        self.qty, self.avg = 0, 0.0

    def apply(self, signed_qty: int, price: float, lot: int) -> float:
        """Average-cost accounting; returns realised P&L (Rs) from the closing part."""
        if self.qty == 0 or (self.qty > 0) == (signed_qty > 0):
            n = self.qty + signed_qty
            self.avg = (self.avg * abs(self.qty) + price * abs(signed_qty)) / abs(n)
            self.qty = n
            return 0.0
        close = min(abs(signed_qty), abs(self.qty))
        sign = 1 if self.qty > 0 else -1
        pnl = close * lot * (price - self.avg) * sign
        left = abs(signed_qty) - close
        if left > 0:
            self.qty, self.avg = (left if signed_qty > 0 else -left), price
        else:
            self.qty += (close if self.qty < 0 else -close)
            if self.qty == 0:
                self.avg = 0.0
        return pnl


def compute(trades: list[dict], tick: int, market: Market, start_cash: float) -> dict:
    """trades: dicts with id,tick,symbol,side,qty,price,fee ordered by id."""
    insts = {s: market.uni.parse(s) for s in {t["symbol"] for t in trades}}
    timeline = [(t["tick"], 0, i, "trade", t) for i, t in enumerate(trades)]
    for s, inst in insts.items():
        for j, (et, typ) in enumerate(inst.settlements()):
            timeline.append((et, 2 if typ != "coupon" else 1, j, typ, inst))
    timeline.sort(key=lambda x: (x[0], x[1], x[2]))

    cash, realized, fees = start_cash, 0.0, 0.0
    pos: dict[str, Pos] = {}
    for et, _, _, typ, obj in timeline:
        if et > tick:
            break
        if typ == "trade":
            t = obj
            inst = insts[t["symbol"]]
            p = pos.setdefault(t["symbol"], Pos())
            sq = t["side"] * t["qty"]
            pnl = p.apply(sq, t["price"], inst.lot)
            realized += pnl
            fees += t["fee"]
            cash -= t["fee"]
            if inst.kind == "future":
                cash += pnl                       # variation margin realised on close
            else:
                cash -= sq * inst.lot * t["price"]  # cash instruments / option premium
            continue
        inst = obj
        p = pos.get(inst.symbol)
        if not p or p.qty == 0:
            continue
        if typ == "coupon":
            cash += p.qty * inst.lot * inst.coupon / 2
        elif typ == "mature":
            cash += p.qty * inst.lot * 100.0
            realized += p.qty * inst.lot * (100.0 - p.avg)
            p.qty, p.avg = 0, 0.0
        elif typ == "fut_exp":
            sp = market.settle_value(inst, et)
            pnl = p.qty * inst.lot * (sp - p.avg)
            cash += pnl
            realized += pnl
            p.qty, p.avg = 0, 0.0
        elif typ == "opt_exp":
            iv = market.settle_value(inst, et)
            cash += p.qty * inst.lot * iv
            realized += p.qty * inst.lot * (iv - p.avg)
            p.qty, p.avg = 0, 0.0

    # --- mark to market at `tick`
    positions, equity, margin, neg_deriv, gross = [], cash, 0.0, 0.0, 0.0
    exposure: dict[str, float] = {}
    for sym, p in pos.items():
        if p.qty == 0:
            continue
        inst = insts[sym]
        mid = market.mid(inst, tick)
        unreal = p.qty * inst.lot * (mid - p.avg)
        if inst.kind == "future":
            mtm = unreal
            equity += unreal
            neg_deriv += min(0.0, unreal)
        elif inst.kind == "option":
            mtm = p.qty * inst.lot * mid
            equity += mtm
            neg_deriv += min(0.0, mtm)
        else:
            mtm = p.qty * inst.lot * mid
            equity += mtm
        margin += market.margin(inst, p.qty, tick, mid)
        if inst.kind == "option":      # delta-adjusted underlying exposure
            og = market.option_calc(inst, tick)
            exp_val = og["delta"] * p.qty * inst.lot * og["spot"]
        else:                          # cash instruments / futures: notional
            exp_val = p.qty * inst.lot * mid
        g = group_of(inst)
        exposure[g] = exposure.get(g, 0.0) + exp_val
        gross += abs(p.qty * inst.lot * (market.spot(inst.underlying, tick) if inst.kind in ("future", "option") else mid))
        row = {"symbol": sym, "name": inst.name, "kind": inst.kind, "cls": inst.cls, "qty": p.qty, "lot": inst.lot,
               "avg": round(p.avg, 4), "mid": round(mid, 4), "value": round(mtm, 2),
               "unrealized": round(unreal, 2)}
        if inst.kind == "option":
            g = market.option_calc(inst, tick)
            row.update(delta=round(g["delta"] * p.qty * inst.lot, 2), iv=round(g["iv"], 4))
        positions.append(row)

    return {"cash": round(cash, 2), "equity": round(equity, 2), "margin": round(margin, 2),
            "free_funds": round(cash + neg_deriv - margin, 2), "realized": round(realized, 2),
            "fees": round(fees, 2), "gross_exposure": round(gross, 2),
            "positions": sorted(positions, key=lambda r: r["symbol"]),
            "exposure": {k: round(v, 2) for k, v in exposure.items()},
            "_pos": {s: p.qty for s, p in pos.items()}}
