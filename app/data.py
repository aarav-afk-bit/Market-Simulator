"""Historical data loading.

Real data: put a `data/prices.csv` next to this project (see scripts/fetch_data.py).
Format: first column `date` (ISO), then one column per symbol (daily closes; yields in %).
Any required column that is missing is filled from the built-in *synthetic* generator
(calibrated GARCH / fat-tailed factor model), so the app always runs out of the box.
"""
from __future__ import annotations

import csv
import datetime as dt
from dataclasses import dataclass, field

import numpy as np

from .config import DATA_DIR

# symbol -> (display name, sector, synthetic target level, beta, idio daily vol)
EQUITIES = {
    "RELIANCE": ("Reliance Industries", "Energy", 1400, 1.0, 0.011),
    "TCS": ("Tata Consultancy Services", "IT", 3200, 0.7, 0.010),
    "HDFCBANK": ("HDFC Bank", "Banks", 1000, 1.0, 0.009),
    "INFY": ("Infosys", "IT", 1500, 0.8, 0.011),
    "ICICIBANK": ("ICICI Bank", "Banks", 1400, 1.1, 0.010),
    "ITC": ("ITC", "FMCG", 420, 0.6, 0.009),
    "SBIN": ("State Bank of India", "Banks", 850, 1.3, 0.013),
    "BHARTIARTL": ("Bharti Airtel", "Telecom", 2000, 0.8, 0.012),
    "LT": ("Larsen & Toubro", "Industrials", 3700, 1.1, 0.012),
    "HINDUNILVR": ("Hindustan Unilever", "FMCG", 2400, 0.5, 0.009),
}
OTHER = {  # symbol -> (kind, synthetic start/target level)
    "NIFTY": ("price", 25000),
    "USDINR": ("price", 88.0),
    "EURINR": ("price", 102.0),
    "XAUUSD": ("price", 4000.0),
    "XAGUSD": ("price", 50.0),
    "WTI": ("price", 62.0),
    "Y3M": ("yield", 5.5),
    "Y10": ("yield", 6.6),
}
REQUIRED = list(EQUITIES) + list(OTHER)


@dataclass
class MarketData:
    dates: list[str]
    series: dict[str, np.ndarray]
    kind: dict[str, str]
    source: str = "synthetic"
    notes: list[str] = field(default_factory=list)


def _business_days(start: dt.date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def synthetic(n: int = 2600, seed: int = 7) -> MarketData:
    """Fat-tailed, volatility-clustered, correlated market. Calibrated to roughly
    Indian-market magnitudes (index vol ~16%, FX ~5%, gold ~14%, crude ~35%)."""
    rng = np.random.default_rng(seed)
    t5 = lambda size: rng.standard_t(5, size) / np.sqrt(5 / 3)   # unit variance

    # market factor with GARCH(1,1)
    omega, alpha, beta = 2e-6, 0.09, 0.89
    h = omega / (1 - alpha - beta)
    z = t5(n)
    m = np.zeros(n)
    for i in range(n):
        eps = np.sqrt(h) * z[i]
        m[i] = 0.0004 + eps
        h = omega + alpha * eps * eps + beta * h

    def to_level(rets, target):
        p = np.exp(np.cumsum(rets))
        return target * p / p[-1]

    s: dict[str, np.ndarray] = {}
    s["NIFTY"] = to_level(m + 0.0015 * rng.standard_normal(n), OTHER["NIFTY"][1])
    for sym, (_, _, target, b, iv) in EQUITIES.items():
        r = 0.0002 + b * (m - 0.0004) + iv * t5(n)
        s[sym] = to_level(r, target)
    usd = 0.0001 - 0.15 * m + 0.0028 * rng.standard_normal(n)
    s["USDINR"] = to_level(usd, OTHER["USDINR"][1])
    s["EURINR"] = to_level(0.6 * usd + 0.0045 * rng.standard_normal(n), OTHER["EURINR"][1])
    au = 0.0003 - 0.08 * m + 0.0085 * t5(n)
    s["XAUUSD"] = to_level(au, OTHER["XAUUSD"][1])
    s["XAGUSD"] = to_level(1.4 * (au - 0.0003) + 0.008 * rng.standard_normal(n), OTHER["XAGUSD"][1])
    s["WTI"] = to_level(0.0001 + 0.4 * m + 0.02 * t5(n), OTHER["WTI"][1])
    # yields: mean-reverting, loosely linked
    y3 = np.zeros(n)
    y10 = np.zeros(n)
    y3[0], y10[0] = 5.5, 6.6
    for i in range(1, n):
        d3 = 0.004 * (5.5 - y3[i - 1]) + 0.011 * rng.standard_normal()
        y3[i] = np.clip(y3[i - 1] + d3, 3.0, 9.0)
        d10 = 0.003 * (6.7 - y10[i - 1]) + 0.35 * d3 + 0.03 * rng.standard_normal() - 1.5 * (m[i] - 0.0004)
        y10[i] = np.clip(y10[i - 1] + d10, 4.5, 9.5)
    s["Y3M"], s["Y10"] = y3, y10

    kind = {k: v[0] for k, v in OTHER.items()}
    kind.update({k: "price" for k in EQUITIES})
    dates = _business_days(dt.date(2016, 1, 4), n)
    return MarketData(dates, s, kind, "synthetic",
                      ["Synthetic data: no data/prices.csv found. Run scripts/fetch_data.py for real history."])


def _read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        rd = csv.DictReader(f)
        cols = [c.strip() for c in rd.fieldnames or []]
        rows = list(rd)
    dcol = cols[0]
    dates = [r[dcol].strip()[:10] for r in rows]
    series = {}
    for c in cols[1:]:
        vals = []
        last = np.nan
        for r in rows:
            try:
                v = float(r[c])
                if np.isnan(v):
                    raise ValueError
                last = v
            except (ValueError, TypeError, KeyError):
                v = last
            vals.append(v)
        arr = np.array(vals, dtype=float)
        # back-fill leading NaNs
        if np.isnan(arr).any():
            first = arr[~np.isnan(arr)]
            if len(first) == 0:
                continue
            arr[np.isnan(arr)] = first[0]   # only leading gaps remain after forward-fill
        series[c.strip()] = arr
    return dates, series


def load() -> MarketData:
    path = DATA_DIR / "prices.csv"
    if not path.exists():
        return synthetic()
    dates, series = _read_csv(path)
    n = len(dates)
    kind = {k: v[0] for k, v in OTHER.items()}
    kind.update({k: "price" for k in EQUITIES})
    notes, missing = [], [c for c in REQUIRED if c not in series]
    if missing:
        fill = synthetic(max(n, 400))
        for c in missing:
            series[c] = fill.series[c][-n:] if len(fill.series[c]) >= n else np.resize(fill.series[c], n)
        notes.append("Filled from synthetic data: " + ", ".join(missing))
    series = {k: np.asarray(v[:n], dtype=float) for k, v in series.items() if k in REQUIRED}
    for k, v in series.items():
        if kind[k] == "price" and (v <= 0).any():
            raise ValueError(f"non-positive price in column {k}")
    return MarketData(dates, series, kind, "historical" if not missing else "mixed", notes)
