"""Deterministic price engine.

Historical close-to-close moves are *replayed*; the path inside each day is a
Brownian bridge whose volatility follows the realised (EWMA) volatility of that
asset, so intraday behaviour inherits real volatility clustering. Every value is a
pure function of (seed, symbol, tick) -> any serverless instance returns identical
prices, with no shared state needed.
"""
from __future__ import annotations

import math
import zlib
from functools import lru_cache

import numpy as np

from .config import TICKS_PER_DAY
from .data import EQUITIES, MarketData

LAMBDA = 0.94
FLOOR = {"price": 0.002, "yield": 0.015}

GROUPS = {
    "EQUITY": ["NIFTY", *EQUITIES],
    "BANKS": ["HDFCBANK", "ICICIBANK", "SBIN"],
    "IT": ["TCS", "INFY"],
    "GOLD": ["XAUUSD"], "SILVER": ["XAGUSD"], "CRUDE": ["WTI"],
    "METALS": ["XAUUSD", "XAGUSD"], "COMMODITIES": ["XAUUSD", "XAGUSD", "WTI"],
    "USD": ["USDINR"], "EUR": ["EURINR"], "FX": ["USDINR", "EURINR"],
    "RATES": ["Y3M", "Y10"],
}


def target_matches(target: str, name: str) -> bool:
    t = target.upper()
    return t == name or name in GROUPS.get(t, ())


class Engine:
    def __init__(self, data: MarketData, start_idx: int, seed: int, days: int):
        self.data, self.start, self.seed = data, start_idx, seed
        self.max_days = max(1, min(days, len(data.dates) - start_idx - 1))
        self.max_tick = self.max_days * TICKS_PER_DAY - 1
        self._sig = {k: self._ewma(v, data.kind[k]) for k, v in data.series.items()}
        self._path = lru_cache(maxsize=8192)(self._path_impl)

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _ewma(arr: np.ndarray, kind: str) -> np.ndarray:
        r = np.zeros(len(arr))
        r[1:] = np.diff(np.log(arr)) if kind == "price" else np.diff(arr)
        var = float(np.var(r[1:61])) if len(r) > 61 else float(np.var(r))
        out = np.empty(len(arr))
        for i, x in enumerate(r):
            var = LAMBDA * var + (1 - LAMBDA) * x * x
            out[i] = math.sqrt(var)
        return np.maximum(out, FLOOR[kind])

    def day_of(self, tick: int) -> int:
        return min(max(tick, 0) // TICKS_PER_DAY, self.max_days - 1)

    def date_of(self, day: int) -> str:
        return self.data.dates[self.start + min(day, self.max_days - 1) + 1]

    def daily_sigma(self, name: str, tick: int) -> float:
        return float(self._sig[name][self.start + self.day_of(tick) + 1])

    def annual_vol(self, name: str, tick: int) -> float:
        return self.daily_sigma(name, tick) * math.sqrt(252)

    def prev_close(self, name: str, tick: int) -> float:
        return float(self.data.series[name][self.start + self.day_of(tick)])

    # ---------------------------------------------------------------- paths
    def _path_impl(self, name: str, day: int) -> np.ndarray:
        h = self.start + day
        a, b = float(self.data.series[name][h]), float(self.data.series[name][h + 1])
        sigma = float(self._sig[name][h + 1])
        n = TICKS_PER_DAY
        k = np.arange(n + 1) / n
        rng = np.random.default_rng([self.seed, zlib.crc32(name.encode()), day])
        w = np.concatenate([[0.0], np.cumsum(rng.standard_normal(n))]) / math.sqrt(n)
        bridge = w - k * w[-1]
        if self.data.kind[name] == "price":
            return np.exp(math.log(a) + (math.log(b) - math.log(a)) * k + sigma * bridge)
        return a + (b - a) * k + sigma * bridge

    def raw(self, name: str, tick: int) -> float:
        tick = min(max(tick, 0), self.max_tick)
        day, k = divmod(tick, TICKS_PER_DAY)
        return float(self._path(name, day)[k])

    def level(self, name: str, tick: int, events=()) -> float:
        """Raw replay level plus admin news shocks (multiplicative for prices,
        additive percentage points for yields)."""
        v = self.raw(name, tick)
        is_price = self.data.kind[name] == "price"
        for e in events:
            if e["tick"] <= tick and target_matches(e["target"], name):
                v = v * (1 + e["shock"]) if is_price else v + e["shock"]
        return max(v, 1e-6) if is_price else max(v, 0.05)
