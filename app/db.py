"""Persistence: users, trades, news events and the contest clock (one row)."""
from __future__ import annotations

import time

from sqlalchemy import event, Float, ForeignKey, Integer, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import NullPool

from .config import DATABASE_URL, DEFAULT_SEC_PER_TICK

_sqlite = DATABASE_URL.startswith("sqlite")
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if _sqlite else {},
    poolclass=None if _sqlite else NullPool,     # serverless: don't hold connections
    pool_pre_ping=not _sqlite,
)


if _sqlite:                                   # many simultaneous contestants: WAL lets readers and the writer overlap
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(conn, _):
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=8000")
        cur.close()
SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    team: Mapped[str] = mapped_column(String(40), default="")
    pin_hash: Mapped[str] = mapped_column(String(64))
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created: Mapped[float] = mapped_column(Float, default=time.time)


class Trade(Base):
    __tablename__ = "trades"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    tick: Mapped[int] = mapped_column(Integer)
    symbol: Mapped[str] = mapped_column(String(40))
    side: Mapped[int] = mapped_column(Integer)          # +1 buy, -1 sell
    qty: Mapped[int] = mapped_column(Integer)           # lots
    price: Mapped[float] = mapped_column(Float)
    fee: Mapped[float] = mapped_column(Float)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tick: Mapped[int] = mapped_column(Integer, index=True)
    target: Mapped[str] = mapped_column(String(20))
    shock: Mapped[float] = mapped_column(Float)         # fraction (prices) / pct-points (yields)
    headline: Mapped[str] = mapped_column(String(200))


class State(Base):
    __tablename__ = "state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(10), default="idle")   # idle|running|paused
    base_tick: Mapped[int] = mapped_column(Integer, default=0)
    anchor_ts: Mapped[float] = mapped_column(Float, default=0.0)
    sec_per_tick: Mapped[float] = mapped_column(Float, default=DEFAULT_SEC_PER_TICK)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))


def get_setting(s, key: str, default: str) -> str:
    row = s.get(Setting, key)
    return row.value if row else default


def set_setting(s, key: str, value: str):
    row = s.get(Setting, key)
    if row:
        row.value = value
    else:
        s.add(Setting(key=key, value=value))
    s.commit()


_ready = False


def init_db():
    global _ready
    if _ready:
        return
    Base.metadata.create_all(engine)
    with SessionLocal() as s:
        if s.get(State, 1) is None:
            try:
                s.add(State(id=1))
                s.commit()
            except Exception:       # another cold-started instance created it first
                s.rollback()
    _ready = True


def current_tick(st: State, max_tick: int) -> tuple[int, str]:
    """Contest clock: tick advances with wall-clock time while running."""
    tick = st.base_tick
    if st.status == "running":
        tick += int((time.time() - st.anchor_ts) / max(st.sec_per_tick, 1e-3))
    if tick >= max_tick:
        return max_tick, "finished"
    return tick, st.status


def load_events(s) -> list[dict]:
    return [{"id": e.id, "tick": e.tick, "target": e.target, "shock": e.shock, "headline": e.headline}
            for e in s.scalars(select(Event).order_by(Event.tick, Event.id))]
