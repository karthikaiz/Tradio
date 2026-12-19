"""The frozen Supabase schema (`tradio`) as models, plus the async session. Tables are never created
here: production already has them. The `bot_*` tables are written by AlgoBot; Tradio only reads them."""
import enum
import os
from datetime import datetime, timezone
from functools import cache

from sqlalchemy import Boolean, DateTime, Enum, Float, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import NullPool

SCHEMA = "tradio"


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class OrderSide(str, enum.Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderStatus(str, enum.Enum):
    EXECUTED = "EXECUTED"
    FAILED = "FAILED"


class TradeReason(str, enum.Enum):
    MOMENTUM = "MOMENTUM"
    NEWS = "NEWS"
    LONG_TERM = "LONG_TERM"
    FRIEND_TIP = "FRIEND_TIP"
    GUT_FEELING = "GUT_FEELING"
    CHART_PATTERN = "CHART_PATTERN"
    SECTOR_TREND = "SECTOR_TREND"
    CUSTOM = "CUSTOM"


def _enum(cls):
    return Enum(cls, native_enum=False)  # stored as VARCHAR, as in production


class User(Base):
    __tablename__ = "users"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    clerk_id: Mapped[str | None] = mapped_column(String(128), unique=True, index=True)  # Supabase user id
    username: Mapped[str] = mapped_column(String(50), unique=True)
    virtual_balance: Mapped[float] = mapped_column(Numeric(15, 2), default=100000.00)
    goal: Mapped[str | None] = mapped_column(String(16))  # unused column, kept: the schema is frozen


class Portfolio(Base):
    __tablename__ = "portfolio"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.users.id"))
    ticker_symbol: Mapped[str] = mapped_column(String(20))
    total_quantity: Mapped[int]
    avg_buy_price: Mapped[float] = mapped_column(Numeric(15, 2))


class Watchlist(Base):
    __tablename__ = "watchlist"
    __table_args__ = (UniqueConstraint("user_id", "ticker_symbol", name="uq_watchlist_user_ticker"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.users.id"), index=True)
    ticker_symbol: Mapped[str] = mapped_column(String(20))
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.users.id"))
    ticker_symbol: Mapped[str] = mapped_column(String(20))
    order_side: Mapped[OrderSide] = mapped_column(_enum(OrderSide))
    quantity: Mapped[int]
    execution_price: Mapped[float] = mapped_column(Numeric(15, 2))
    realized_pnl: Mapped[float | None] = mapped_column(Numeric(15, 2))
    status: Mapped[OrderStatus] = mapped_column(_enum(OrderStatus), default=OrderStatus.EXECUTED)
    trade_reason: Mapped[TradeReason | None] = mapped_column(_enum(TradeReason))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class BotStatus(Base):
    __tablename__ = "bot_status"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="STOPPED")
    climate_score: Mapped[int | None]
    climate_regime: Mapped[str | None] = mapped_column(String(30))
    circuit_breaker: Mapped[str] = mapped_column(String(10), default="OK")
    last_heartbeat: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    daily_pnl: Mapped[float | None] = mapped_column(Float)
    open_positions_count: Mapped[int] = mapped_column(default=0)


class BotPosition(Base):
    __tablename__ = "bot_positions"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    ticker: Mapped[str] = mapped_column(String(20), index=True)
    entry_price: Mapped[float] = mapped_column(Float)
    current_price: Mapped[float | None] = mapped_column(Float)
    stop_loss: Mapped[float | None] = mapped_column(Float)
    target_1: Mapped[float | None] = mapped_column(Float)
    target_2: Mapped[float | None] = mapped_column(Float)
    quantity: Mapped[int]
    pnl: Mapped[float | None] = mapped_column(Float)
    conviction: Mapped[float | None] = mapped_column(Float)
    thesis: Mapped[str | None] = mapped_column(Text)
    strategy: Mapped[str] = mapped_column(String(20), default="SWING")
    entry_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    hold_days_min: Mapped[int | None]
    hold_days_max: Mapped[int | None]
    is_open: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class BotScanResult(Base):
    __tablename__ = "bot_scan_results"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    date: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD
    ticker: Mapped[str] = mapped_column(String(20))
    fundamental_score: Mapped[float | None] = mapped_column(Float)
    tier: Mapped[str | None] = mapped_column(String(10))
    climate_score: Mapped[int | None]
    action: Mapped[str] = mapped_column(String(20))  # BOUGHT | SKIPPED | DISQUALIFIED
    skip_reason: Mapped[str | None] = mapped_column(String(200))
    conviction: Mapped[float | None] = mapped_column(Float)
    llm_thesis: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class BotLog(Base):
    __tablename__ = "bot_logs"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    level: Mapped[str] = mapped_column(String(10))  # TRADE | INFO | WARNING | ERROR
    message: Mapped[str] = mapped_column(Text)


@cache
def sessions() -> async_sessionmaker[AsyncSession]:
    # NullPool: Supabase's transaction pooler (pgbouncer) owns pooling; one engine per process, never per request.
    engine = create_async_engine(os.environ["DATABASE_URL"], poolclass=NullPool)
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_db():
    async with sessions()() as session:
        yield session
