"""Central configuration. Everything can be overridden with environment variables
(set them in the Vercel dashboard for a deployed contest)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

# --- time model -----------------------------------------------------------
TICKS_PER_DAY = 375            # 1 tick = 1 simulated minute (NSE 09:15-15:30)
DAYS_PER_YEAR = 252
TICKS_PER_YEAR = TICKS_PER_DAY * DAYS_PER_YEAR
FUT_CYCLE_DAYS = 21            # one "month" = 21 trading days
COUPON_PERIOD_DAYS = 126       # semi-annual coupons

# --- contest settings -----------------------------------------------------
SEED = int(os.getenv("SIM_SEED", "20260"))
START_CASH = float(os.getenv("START_CASH", 10_000_000))      # Rs 1 crore
CONTEST_DAYS = int(os.getenv("CONTEST_DAYS", "30"))          # trading days replayed
DEFAULT_SEC_PER_TICK = float(os.getenv("SEC_PER_TICK", "0.2"))  # 0.2s -> 75s per day
REPLAY_START_DATE = os.getenv("REPLAY_START_DATE", "")       # e.g. 2020-02-03
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "change-me")
USD_RATE = float(os.getenv("USD_RATE", "0.04"))              # USD cash rate (futures carry)
EUR_RATE = float(os.getenv("EUR_RATE", "0.02"))

# --- risk rules --------------------------------------------------------------
MAX_CONCENTRATION = float(os.getenv("MAX_CONCENTRATION", "0.30"))   # max share of net worth in one underlying

# --- automatic news (momentum-aware, deterministic) ------------------------
AUTO_NEWS = os.getenv("AUTO_NEWS", "1").lower() not in ("0", "false", "no", "off", "")
NEWS_SLOT_TICKS = int(os.getenv("NEWS_SLOT_TICKS", "45"))    # a news chance every 45 sim-minutes
NEWS_RATE = float(os.getenv("NEWS_RATE", "0.3"))             # prob. of a story per slot (~2.5 / day)

# --- database -------------------------------------------------------------
_db = os.getenv("DATABASE_URL", "")
if _db.startswith("postgres://"):
    _db = _db.replace("postgres://", "postgresql+psycopg2://", 1)
elif _db.startswith("postgresql://"):
    _db = _db.replace("postgresql://", "postgresql+psycopg2://", 1)
if not _db:
    # Vercel's filesystem is read-only except /tmp (and /tmp is NOT shared between
    # function instances) -> only OK for local development / a quick demo.
    _db = "sqlite:////tmp/market.db" if os.getenv("VERCEL") else f"sqlite:///{ROOT / 'market.db'}"
DATABASE_URL = _db

# --- microstructure -------------------------------------------------------
IMPACT_BPS_PER_UNIT_LIQ = 10.0   # price impact (bps) when order notional == liquidity
MAX_IMPACT = 0.02
MAX_ORDER_LOTS = 100_000
