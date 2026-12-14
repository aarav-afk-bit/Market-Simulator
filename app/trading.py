"""Order execution: validation, funds check, concentration limit, fee, and insertion of the Trade row."""
from __future__ import annotations

from . import ledger
from .db import Trade
from .instruments import Instrument


class TradeError(Exception):
    pass


def fill(s, user_id: int, inst: Instrument, side: int, qty: int, tick: int, mkt, trades: list[dict],
         cash0: float, cap: float) -> tuple[dict, dict]:
    """Execute a market order at `tick`. Returns (new trade row, portfolio after).
    Raises TradeError with a user-readable reason."""
    if not inst.tradable:
        raise TradeError(f"{inst.symbol} is a reference chart only - trade the Nifty ETF (NIFTYBEES) instead")
    if inst.expiry_tick is not None and tick >= inst.expiry_tick:
        raise TradeError(f"{inst.symbol} has matured")
    before = ledger.compute(trades, tick, mkt, cash0)
    if side < 0 and before["_pos"].get(inst.symbol, 0) < qty:
        raise TradeError("You can only sell what you own - you hold fewer lots than you are selling")
    px = mkt.exec_price(inst, tick, side, qty)
    fee = mkt.fee(inst, qty, px)
    probe = trades + [{"id": 10 ** 12, "tick": tick, "symbol": inst.symbol, "side": side, "qty": qty, "price": px, "fee": fee}]
    after = ledger.compute(probe, tick, mkt, cash0)
    if side > 0 and after["cash"] < 0:
        raise TradeError(f"Not enough cash: this needs Rs {qty * inst.lot * px + fee:,.0f} but you have Rs {before['cash']:,.0f}")
    g = ledger.group_of(inst)
    e_after, e_before = after["exposure"].get(g, 0.0), before["exposure"].get(g, 0.0)
    if side > 0 and cap < 1.0 and e_after > cap * max(after["equity"], 0.0) + 1 and e_after > e_before:
        pct = e_after / after["equity"] * 100 if after["equity"] > 0 else float("inf")
        raise TradeError(f"Concentration limit: this trade would put {pct:.1f}% of your net worth in {g} "
                         f"(an ETF counts together with the index/commodity it tracks; max {cap * 100:.0f}%). "
                         f"Reduce the size or diversify.")
    t = Trade(user_id=user_id, tick=tick, symbol=inst.symbol, side=side, qty=qty, price=px, fee=fee)
    s.add(t)
    s.flush()
    return {"id": t.id, "tick": tick, "symbol": inst.symbol, "side": side, "qty": qty, "price": px, "fee": fee}, after
