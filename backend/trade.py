"""Fills, portfolio and the orders journal. A fill is a live quote ± slippage; no quote means no fill.
Money is Decimal rounded to the paisa. Every failure is a `Rejected` carrying the HTTP status and the exact
detail AlgoBot parses."""
import logging
import os
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import prices
from db import Order, OrderSide, Portfolio, TradeReason, User

log = logging.getLogger("tradio.trade")
SLIPPAGE_BPS = float(os.getenv("PAPER_SLIPPAGE_BPS", "0"))  # buys fill above the quote, sells below


class Rejected(Exception):
    def __init__(self, status: int, detail: dict):
        self.status, self.detail = status, detail


def money(v) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


async def _fill_price(ticker: str, side: OrderSide) -> Decimal:
    """Gate and quote happen before any transaction, so no row lock is held while Angel is slow (B3)."""
    status = prices.market_status()
    if not status["open"]:
        raise Rejected(400, {"error": "Market closed", "reason": status["reason"], "next_open": status["next_open"]})
    try:
        quote = await prices.get_price(ticker)
    except prices.PriceError as e:
        raise Rejected(503, {"error": "Market data unavailable", "ticker": ticker, "reason": e.reason})
    return money(quote * (1 + (1 if side == OrderSide.BUY else -1) * SLIPPAGE_BPS / 10_000))


async def _locked(db: AsyncSession, user_id: int, ticker: str) -> tuple[User, Portfolio | None]:
    """The user row and the holding, locked until commit (B1). SQLite ignores FOR UPDATE; Postgres honours it."""
    user = (await db.execute(select(User).where(User.id == user_id).with_for_update())).scalar_one()
    held = select(Portfolio).where(Portfolio.user_id == user_id, Portfolio.ticker_symbol == ticker).with_for_update()
    return user, (await db.execute(held)).scalar_one_or_none()


async def buy(db: AsyncSession, user_id: int, ticker: str, qty: int, reason: TradeReason | None) -> dict:
    price = await _fill_price(ticker, OrderSide.BUY)
    cost = money(price * qty)
    user, holding = await _locked(db, user_id, ticker)
    cash = money(user.virtual_balance)
    if cost > cash:
        raise Rejected(400, {"error": "Insufficient balance", "required": float(cost), "available": float(cash)})
    user.virtual_balance = cash - cost
    if holding is None:
        db.add(Portfolio(user_id=user_id, ticker_symbol=ticker, total_quantity=qty, avg_buy_price=price))
    else:
        held = holding.total_quantity
        holding.avg_buy_price = money((held * money(holding.avg_buy_price) + qty * price) / (held + qty))
        holding.total_quantity = held + qty
    order = Order(user_id=user_id, ticker_symbol=ticker, order_side=OrderSide.BUY, quantity=qty,
                  execution_price=price, trade_reason=reason)
    db.add(order)
    await db.commit()
    log.info("BUY %d %s @ %s, user %d, cash %s", qty, ticker, price, user_id, user.virtual_balance)
    return {"order_id": order.id, "ticker": ticker, "quantity": qty, "execution_price": float(price),
            "total_cost": float(cost), "new_balance": float(money(user.virtual_balance))}


async def sell(db: AsyncSession, user_id: int, ticker: str, qty: int, reason: TradeReason | None) -> dict:
    price = await _fill_price(ticker, OrderSide.SELL)
    user, holding = await _locked(db, user_id, ticker)
    if holding is None:
        raise Rejected(400, {"error": "No position found", "ticker": ticker})
    if qty > holding.total_quantity:
        raise Rejected(400, {"error": "Insufficient holdings", "requested": qty, "available": holding.total_quantity})
    proceeds = money(price * qty)
    pnl = money((price - money(holding.avg_buy_price)) * qty)
    user.virtual_balance = money(user.virtual_balance) + proceeds
    if holding.total_quantity == qty:
        await db.delete(holding)
    else:
        holding.total_quantity -= qty
    order = Order(user_id=user_id, ticker_symbol=ticker, order_side=OrderSide.SELL, quantity=qty,
                  execution_price=price, realized_pnl=pnl, trade_reason=reason)
    db.add(order)
    await db.commit()
    log.info("SELL %d %s @ %s, P&L %s, user %d, cash %s", qty, ticker, price, pnl, user_id, user.virtual_balance)
    return {"order_id": order.id, "ticker": ticker, "quantity": qty, "execution_price": float(price),
            "proceeds": float(proceeds), "realized_pnl": float(pnl), "new_balance": float(money(user.virtual_balance))}


async def orders(db: AsyncSession, user_id: int, limit: int, offset: int) -> list[dict]:
    rows = await db.execute(select(Order).where(Order.user_id == user_id)
                            .order_by(Order.timestamp.desc(), Order.id.desc()).limit(limit).offset(offset))
    return [{"order_id": o.id, "ticker": o.ticker_symbol, "side": o.order_side.value, "quantity": o.quantity,
             "execution_price": float(o.execution_price),
             "realized_pnl": None if o.realized_pnl is None else float(o.realized_pnl),
             "status": o.status.value, "trade_reason": o.trade_reason.value if o.trade_reason else None,
             "timestamp": o.timestamp.isoformat()} for o in rows.scalars()]


async def portfolio(db: AsyncSession, user_id: int) -> dict | None:
    """None if the user does not exist. A holding with no quote shows `current_price: null` and its reason; for
    the totals it counts at cost (so it adds no unrealized P&L) because AlgoBot formats the totals as numbers."""
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        return None
    held = (await db.execute(select(Portfolio).where(Portfolio.user_id == user_id))).scalars().all()
    quotes, errors = await prices.get_quotes([h.ticker_symbol for h in held])
    realized = (await db.execute(select(func.sum(Order.realized_pnl)).where(
        Order.user_id == user_id, Order.order_side == OrderSide.SELL))).scalar()

    rows, invested, value = [], Decimal(0), Decimal(0)
    for h in held:
        cost = money(h.avg_buy_price * h.total_quantity)
        quote = quotes.get(h.ticker_symbol.upper())
        now = money(quote["price"] * h.total_quantity) if quote else None
        invested += cost
        value += cost if now is None else now
        rows.append({
            "ticker": h.ticker_symbol, "quantity": h.total_quantity, "avg_buy_price": float(money(h.avg_buy_price)),
            "current_price": round(quote["price"], 2) if quote else None, "invested_value": float(cost),
            "current_value": None if now is None else float(now),
            "unrealized_pnl": None if now is None else float(now - cost),
            "unrealized_pnl_pct": None if now is None else round(float((now - cost) / cost * 100), 2) if cost else 0.0,
            "error": None if quote else errors.get(h.ticker_symbol.upper(), "No quote returned"),
        })
    unrealized = value - invested
    return {"available_balance": float(money(user.virtual_balance)), "total_invested": float(invested),
            "total_current_value": float(value), "total_unrealized_pnl": float(unrealized),
            "total_unrealized_pnl_pct": round(float(unrealized / invested * 100), 2) if invested else 0.0,
            "total_realized_pnl": float(money(realized or 0)), "holdings": rows}
