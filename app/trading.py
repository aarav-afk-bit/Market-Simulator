"""Order execution shared by manual orders and algos: validation, margin / funds,
concentration limit, fee, and insertion of the Trade row."""
from __future__ import annotations

from . import ledger
from .config import TICKS_PER_DAY
from .db import Trade
from .instruments import Instrument, Universe


class TradeError(Exception):
    pass


def fill(s, user_id: int, inst: Instrument, side: int, qty: int, tick: int, mkt, trades: list[dict],
         cash0: float, cap: float) -> tuple[dict, dict]:
    """Execute a market order at `tick` (which may be earlier than 'now' when an algo catches up).
    Returns (new trade row, portfolio after). Raises TradeError with a user-readable reason."""
    day = tick // TICKS_PER_DAY
    if inst.kind == "spot":
        raise TradeError(f"{inst.symbol} is a reference series - trade its futures or ETF instead")
    if inst.expiry_tick is not None and tick >= inst.expiry_tick:
        raise TradeError(f"{inst.symbol} has expired / matured")
    if inst.kind in ("future", "option"):
        if inst.expiry_day not in Universe.expiries(day):
            raise TradeError("Only the two nearest expiries are tradable")
        if inst.kind == "option":
            spot = mkt.spot(inst.underlying, tick)
            if abs(inst.strike / spot - 1) > 0.35:
                raise TradeError("Strike is too far from the money (max +-35%)")
    before = ledger.compute(trades, tick, mkt, cash0)
    if inst.cash_like and side < 0 and before["_pos"].get(inst.symbol, 0) < qty:
        raise TradeError("Short selling is not allowed in cash instruments - you hold fewer lots than you are selling")
    px = mkt.exec_price(inst, tick, side, qty)
    fee = mkt.fee(inst, qty, px)
    probe = trades + [{"id": 10 ** 12, "tick": tick, "symbol": inst.symbol, "side": side, "qty": qty, "price": px, "fee": fee}]
    after = ledger.compute(probe, tick, mkt, cash0)
    if after["free_funds"] < 0 and after["free_funds"] < before["free_funds"] - fee - 1:
        raise TradeError(f"Insufficient funds/margin: free funds would be Rs {after['free_funds']:,.0f} "
                         f"(margin required Rs {after['margin']:,.0f})")
    g = ledger.group_of(inst)
    e_after, e_before = abs(after["exposure"].get(g, 0.0)), abs(before["exposure"].get(g, 0.0))
    if cap < 1.0 and e_after > cap * max(after["equity"], 0.0) + 1 and e_after > e_before:
        pct = e_after / after["equity"] * 100 if after["equity"] > 0 else float("inf")
        raise TradeError(f"Concentration limit: this trade would put {pct:.1f}% of your net worth in {g} "
                         f"(stock, ETF, futures and options on it count together; max {cap * 100:.0f}%). "
                         f"Reduce the size or diversify.")
    t = Trade(user_id=user_id, tick=tick, symbol=inst.symbol, side=side, qty=qty, price=px, fee=fee)
    s.add(t)
    s.flush()
    return {"id": t.id, "tick": tick, "symbol": inst.symbol, "side": side, "qty": qty, "price": px, "fee": fee}, after
