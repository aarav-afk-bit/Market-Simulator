"""Portfolio accounting. A portfolio is a pure function of the trade list and the
current tick (bond coupons and maturities are derived from the ledger), so nothing
but trades has to be stored. Everything is long-only and fully paid for in cash."""
from __future__ import annotations

from .market import Market

ETF_GROUP = {"NIFTYBEES": "NIFTY", "GOLDETF": "GOLD", "SILVERETF": "SILVER"}


def group_of(inst) -> str:
    """Concentration group: an ETF joins the index/commodity it tracks (so gold ETF + gold count
    together); every stock, bond issue and currency is its own group; an option counts with its underlying."""
    return ETF_GROUP.get(inst.symbol, inst.underlying if inst.kind == "option" else inst.symbol)


class Pos:
    __slots__ = ("qty", "avg")

    def __init__(self):
        self.qty, self.avg = 0, 0.0

    def apply(self, signed_qty: int, price: float, lot: int) -> float:
        """Average-cost accounting; returns realised P&L (Rs) from the part sold."""
        if signed_qty > 0:
            n = self.qty + signed_qty
            self.avg = (self.avg * self.qty + price * signed_qty) / n
            self.qty = n
            return 0.0
        sold = min(-signed_qty, self.qty)
        pnl = sold * lot * (price - self.avg)
        self.qty -= sold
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
            realized += p.apply(sq, t["price"], inst.lot)
            fees += t["fee"]
            cash -= t["fee"] + sq * inst.lot * t["price"]
            continue
        inst = obj
        p = pos.get(inst.symbol)
        if not p or p.qty == 0:
            continue
        if typ == "coupon":
            cash += p.qty * inst.lot * inst.coupon / 2
        elif typ == "opt_exp":
            iv = market.settle_value(inst, et)
            cash += p.qty * inst.lot * iv
            realized += p.qty * inst.lot * (iv - p.avg)
            p.qty, p.avg = 0, 0.0
        elif typ == "mature":
            cash += p.qty * inst.lot * 100.0
            realized += p.qty * inst.lot * (100.0 - p.avg)
            p.qty, p.avg = 0, 0.0

    # --- mark to market at `tick`
    positions, equity = [], cash
    exposure: dict[str, float] = {}
    for sym, p in pos.items():
        if p.qty == 0:
            continue
        inst = insts[sym]
        mid = market.mid(inst, tick)
        value = p.qty * inst.lot * mid
        equity += value
        g = group_of(inst)
        exposure[g] = exposure.get(g, 0.0) + value
        positions.append({"symbol": sym, "name": inst.name, "kind": inst.kind, "cls": inst.cls, "qty": p.qty, "lot": inst.lot,
                          "avg": round(p.avg, 4), "mid": round(mid, 4), "value": round(value, 2),
                          "unrealized": round(p.qty * inst.lot * (mid - p.avg), 2)})

    return {"cash": round(cash, 2), "equity": round(equity, 2), "realized": round(realized, 2), "fees": round(fees, 2),
            "positions": sorted(positions, key=lambda r: r["symbol"]),
            "exposure": {k: round(v, 2) for k, v in exposure.items()},
            "_pos": {s: p.qty for s, p in pos.items()}}
