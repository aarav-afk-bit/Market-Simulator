"""Automatic, momentum-aware news generator.

News is a *pure function of (seed, time slot)* - nothing is written to the database,
so every serverless instance shows the same headlines at the same moment.

Every NEWS_SLOT_TICKS ticks there is a NEWS_RATE chance of a story. The story's
target (index, sector, stock, FX, commodity, rates) is drawn at random; its direction
is random but tilted by the recent momentum of that target (3-day z-score), so
trending markets tend to attract news in the direction of the trend, while still
allowing reversals. The size scales with the asset's own realised volatility.
"""
from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from .config import TICKS_PER_DAY
from .data import EQUITIES
from .engine import GROUPS, Engine

TARGETS = ([("EQUITY", 3.0), ("BANKS", 1.0), ("IT", 1.0), ("USD", 1.5), ("EUR", 0.5), ("GOLD", 1.5),
            ("SILVER", 0.7), ("CRUDE", 1.5), ("RATES", 1.5)] + [(s, 0.5) for s in EQUITIES])
REP = {"EQUITY": ["NIFTY"]}          # series used to measure momentum of a target
MOMENTUM_TILT = 0.18                 # P(up) = 0.5 + tilt * z   (clipped to 15%..85%)

GENERIC = {
    "EQUITY": (["Markets rally as foreign inflows return", "Sensex and Nifty climb on upbeat global cues",
                "Benchmark indices jump after strong macro data"],
               ["Equities slide on global risk-off", "Nifty drops as FIIs turn net sellers",
                "Markets fall on weak global cues and profit booking"]),
    "BANKS": (["Bank stocks rally on strong credit growth", "Lenders surge as asset quality improves"],
              ["Bank shares fall on fresh NPA worries", "Lenders slip as margins come under pressure"]),
    "IT": (["IT stocks jump on large US deal wins", "Tech shares climb as dollar revenue outlook improves"],
           ["IT shares slump on weak US demand outlook", "Tech stocks fall as clients cut discretionary spend"]),
    "USD": (["Rupee slides as the dollar strengthens", "Rupee weakens on heavy importer dollar demand"],
            ["Rupee gains on strong foreign inflows", "Rupee firms as the dollar index softens"]),
    "EUR": (["Euro firms on hawkish ECB signals", "Euro rises against the rupee after upbeat PMI data"],
            ["Euro weakens as eurozone growth disappoints", "Euro slips against the rupee on dovish ECB tone"]),
    "GOLD": (["Gold jumps on safe-haven demand", "Gold rallies as real yields fall"],
             ["Gold slips as the dollar firms", "Gold falls on profit booking after recent rally"]),
    "SILVER": (["Silver surges on industrial demand hopes", "Silver climbs with gold on safe-haven buying"],
               ["Silver drops on weak manufacturing data", "Silver falls as risk appetite improves"]),
    "CRUDE": (["Crude rallies on supply-cut fears", "Oil jumps as inventories draw down more than expected"],
              ["Crude tumbles on demand worries", "Oil slides after a surprise build in inventories"]),
}
STOCK = (["{n} surges after strong quarterly results", "{n} jumps on a large new order win",
          "{n} gains as brokerages upgrade the stock"],
         ["{n} falls after an earnings miss", "{n} slides on regulatory scrutiny",
          "{n} drops as brokerages downgrade the stock"])


def up_prob(z: float) -> float:
    return min(max(0.5 + MOMENTUM_TILT * z, 0.15), 0.85)


class AutoNews:
    def __init__(self, engine: Engine, seed: int, enabled: bool = True, slot: int = 45, rate: float = 0.3):
        self.e, self.seed, self.enabled, self.slot, self.rate = engine, seed, enabled, max(slot, 5), rate
        self._slot_event = lru_cache(maxsize=None)(self._slot_impl)

    def momentum_z(self, target: str, tick: int) -> float:
        names = REP.get(target) or GROUPS.get(target) or [target]
        ref = max(0, tick - 3 * TICKS_PER_DAY)
        zs = []
        for n in names:
            a, b = self.e.raw(n, ref), self.e.raw(n, tick)
            r = math.log(b / a) if self.e.data.kind[n] == "price" else b - a
            zs.append(r / (self.e.daily_sigma(n, tick) * math.sqrt(3)))
        return float(np.clip(sum(zs) / len(zs), -2.5, 2.5))

    def _slot_impl(self, k: int):
        rng = np.random.default_rng([self.seed, 0xA11CE, k])
        hit, pick, tick_off, u_dir, mag, which = rng.random(), rng.random(), int(rng.integers(0, self.slot)), rng.random(), abs(rng.normal(1.0, 0.4)), rng.random()
        tick = k * self.slot + tick_off
        if hit > self.rate or tick > self.e.max_tick:
            return None
        w = np.array([x[1] for x in TARGETS])
        target = TARGETS[int(np.searchsorted(np.cumsum(w / w.sum()), pick))][0]
        z = self.momentum_z(target, tick)
        up = u_dir < up_prob(z)
        if target == "RATES":
            bp = [0.10, 0.15, 0.25][int(which * 3) % 3]
            shock = bp if up else -bp
            head = (f"RBI hawkish: bond yields rise {bp * 100:.0f}bp" if up else f"RBI dovish: bond yields fall {bp * 100:.0f}bp")
        else:
            rep = (REP.get(target) or GROUPS.get(target) or [target])[0]
            sig = self.e.daily_sigma(rep, tick)
            scale = 1.0 if target == "EQUITY" else 1.5
            size = round(float(np.clip(mag, 0.4, 2.2)) * sig * scale, 4)
            shock = size if up else -size
            if target in EQUITIES:
                pool = STOCK[0 if up else 1]
                head = pool[int(which * len(pool)) % len(pool)].format(n=EQUITIES[target][0])
            else:
                pool = GENERIC[target][0 if up else 1]
                head = pool[int(which * len(pool)) % len(pool)]
        return {"id": -(k + 1), "tick": tick, "target": target, "shock": shock, "headline": head, "auto": True}

    def events_upto(self, tick: int) -> list[dict]:
        if not self.enabled:
            return []
        out = []
        for k in range(min(tick, self.e.max_tick) // self.slot + 1):
            ev = self._slot_event(k)
            if ev and ev["tick"] <= tick:
                out.append(ev)
        return out
