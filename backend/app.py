"""The FastAPI app: Supabase-JWT auth, every route, CORS, /health. Logic lives in prices.py and trade.py."""
import asyncio
import base64
import json
import logging
import os
import re
import time
import traceback
from contextlib import asynccontextmanager
from datetime import date

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import prices
import trade
import ui
from db import BotLog, BotPosition, BotScanResult, BotStatus, TradeReason, User, Watchlist, get_db

log = logging.getLogger("tradio.app")
SUPABASE_URL = f"https://{os.getenv('SUPABASE_PROJECT_REF', 'etnpvqalehpzdrrzugmn')}.supabase.co"
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "")
MEMORY_LIMIT_MB = int(os.getenv("MEMORY_LIMIT_MB", "256"))


@asynccontextmanager
async def lifespan(_):
    login = asyncio.create_task(prices.session.keep_alive())  # after the port is open: liveness never waits on Angel
    yield
    login.cancel()


app = FastAPI(title="Tradio API", version="2.0.0", lifespan=lifespan)
app.include_router(ui.router)   # routes only the web UI uses
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:3001", *filter(None, [os.getenv("FRONTEND_URL")])],
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    """A 500 names its cause in the body, so AlgoBot's alerts show it instead of a bare 'Server error'."""
    log.error("Unhandled error on %s %s\n%s", request.method, request.url.path,
              "".join(traceback.format_exception(exc)))
    return JSONResponse({"detail": f"{type(exc).__name__}: {exc}"}, status_code=500)


@app.exception_handler(trade.Rejected)
async def rejected(_, e: trade.Rejected):
    return JSONResponse({"detail": e.detail}, status_code=e.status)


# ── Auth ─────────────────────────────────────────────────────────────────────

_logins: dict[str, tuple[int, float]] = {}   # JWT -> (user id, its exp): Supabase is asked once per token (B4)


def _expiry(jwt: str) -> float:
    """The `exp` claim, read unverified: Supabase has just vouched for the token, this only bounds the cache."""
    try:
        payload = jwt.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"])
    except (IndexError, KeyError, ValueError):
        return 0.0


async def current_user(authorization: str = Header(...), db: AsyncSession = Depends(get_db)) -> int:
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Missing or invalid Authorization header")
    jwt = authorization.removeprefix("Bearer ")
    hit = _logins.get(jwt)
    if hit and hit[1] > time.time():
        return hit[0]
    if not SUPABASE_ANON_KEY:
        raise HTTPException(503, "Auth not configured")
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.get(f"{SUPABASE_URL}/auth/v1/user",
                                    headers={"apikey": SUPABASE_ANON_KEY, "Authorization": authorization})
    except httpx.HTTPError as e:
        log.error("Supabase unreachable: %s", e)
        raise HTTPException(503, "Auth service unavailable")
    if resp.status_code != 200:
        raise HTTPException(401, "Invalid token")
    try:
        supabase_id = resp.json()["id"]
    except (KeyError, ValueError):
        raise HTTPException(503, "Auth service returned unexpected response")

    async with db.begin():
        user = (await db.execute(select(User).where(User.clerk_id == supabase_id))).scalar_one_or_none()
        if user is None:  # first login: the account starts with the default ₹1,00,000
            user = User(clerk_id=supabase_id, username=supabase_id[:50])
            db.add(user)
            await db.flush()
            log.info("Provisioned user %s", supabase_id)
    for k in [k for k, (_, exp) in _logins.items() if exp <= time.time()]:
        del _logins[k]
    _logins[jwt] = (user.id, _expiry(jwt))
    return user.id


# ── Health ───────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    """Liveness, RSS against the VM limit (the 256 MB box is tight) and the price path's own counters."""
    try:
        with open("/proc/self/status") as f:
            kb = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in f) if k in ("VmRSS", "VmSwap")}
        rss = kb["VmRSS"] / 1024
        memory = {"rss_mb": round(rss, 1), "swap_mb": round(kb.get("VmSwap", 0) / 1024, 1),
                  "limit_mb": MEMORY_LIMIT_MB, "pct_of_limit": round(rss / MEMORY_LIMIT_MB * 100, 1)}
    except (OSError, KeyError):  # not Linux
        memory = {"rss_mb": None}
    return {"status": "ok", "memory": memory, "prices": prices.stats,
            "angel_session": "ready" if time.time() < prices.session.expires_at else prices.session.last_error}


# ── Trading ──────────────────────────────────────────────────────────────────

class TradeRequest(BaseModel):
    ticker: str = Field(..., min_length=1, max_length=20)
    quantity: int = Field(..., gt=0)
    trade_reason: TradeReason | None = None


@app.post("/api/trade/buy")
async def buy(req: TradeRequest, db: AsyncSession = Depends(get_db), user_id: int = Depends(current_user)):
    return await trade.buy(db, user_id, req.ticker.upper().strip(), req.quantity, req.trade_reason)


@app.post("/api/trade/sell")
async def sell(req: TradeRequest, db: AsyncSession = Depends(get_db), user_id: int = Depends(current_user)):
    return await trade.sell(db, user_id, req.ticker.upper().strip(), req.quantity, req.trade_reason)


@app.get("/api/portfolio")
async def portfolio(db: AsyncSession = Depends(get_db), user_id: int = Depends(current_user)):
    result = await trade.portfolio(db, user_id)
    if result is None:
        raise HTTPException(404, "User not found")
    return result


@app.get("/api/orders")
async def orders(limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                 db: AsyncSession = Depends(get_db), user_id: int = Depends(current_user)):
    return await trade.orders(db, user_id, limit, offset)


# ── Market data ──────────────────────────────────────────────────────────────

@app.get("/api/market/status")
async def market_status():
    return prices.market_status()


@app.get("/api/market/multi-price")
async def multi_price(tickers: str = Query(...)):
    wanted = [t.strip().upper() for t in tickers.split(",") if t.strip()]
    quotes, errors = await prices.get_quotes(wanted) if wanted else ({}, {})
    return {"prices": {t: {"price": round(quotes[t]["price"], 2), "as_of": quotes[t]["as_of"], "error": None}
                       if t in quotes else {"price": None, "as_of": None, "error": errors.get(t, "No quote returned")}
                       for t in wanted}}


@app.get("/api/market/history")
async def history(ticker: str = Query(...), period: str = Query("1d")):
    if period not in prices.PERIODS:
        raise HTTPException(400, f"Invalid period. Use one of: {set(prices.PERIODS)}")
    try:
        return await prices.history(ticker.upper().strip(), period)
    except prices.UnknownSymbol as e:
        raise HTTPException(404, {"error": "Symbol not found", "ticker": e.ticker})
    except prices.PriceError as e:
        raise HTTPException(503, {"error": e.reason, "ticker": e.ticker})


@app.get("/api/market/search")
async def search(q: str = Query(..., min_length=2)):
    return {"results": await prices.search(q)}


# ── Watchlist and profile ────────────────────────────────────────────────────

class TickerBody(BaseModel):
    ticker: str


@app.get("/api/watchlist")
async def watchlist(db: AsyncSession = Depends(get_db), user_id: int = Depends(current_user)):
    rows = await db.execute(select(Watchlist.ticker_symbol).where(Watchlist.user_id == user_id)
                            .order_by(Watchlist.added_at, Watchlist.id))
    return {"tickers": list(rows.scalars())}


@app.post("/api/watchlist", status_code=201)
async def watch(body: TickerBody, db: AsyncSession = Depends(get_db), user_id: int = Depends(current_user)):
    ticker = body.ticker.upper().strip()
    if not ticker:
        raise HTTPException(400, "Ticker cannot be empty")
    db.add(Watchlist(user_id=user_id, ticker_symbol=ticker))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, f"{ticker} is already in your watchlist")
    return {"ticker": ticker}


@app.delete("/api/watchlist/{ticker}", status_code=204)
async def unwatch(ticker: str, db: AsyncSession = Depends(get_db), user_id: int = Depends(current_user)):
    ticker = ticker.upper().strip()
    gone = await db.execute(delete(Watchlist).where(Watchlist.user_id == user_id, Watchlist.ticker_symbol == ticker))
    await db.commit()
    if gone.rowcount == 0:
        raise HTTPException(404, f"{ticker} not in your watchlist")


@app.get("/api/user/profile")
async def profile(db: AsyncSession = Depends(get_db), user_id: int = Depends(current_user)):
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one()
    return {"username": user.username, "goal": user.goal}


class UsernameBody(BaseModel):
    username: str


@app.patch("/api/user/username")
async def rename(body: UsernameBody, db: AsyncSession = Depends(get_db), user_id: int = Depends(current_user)):
    username = body.username.strip()
    if not re.fullmatch(r"[a-zA-Z0-9_]{3,20}", username):
        raise HTTPException(400, "Username must be 3–20 characters: letters, numbers, underscores only")
    (await db.execute(select(User).where(User.id == user_id))).scalar_one().username = username
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Username already taken")
    return {"username": username}


# ── Bot dashboard: what AlgoBot wrote to its own tables (read-only; now behind login, B8) ──

def _row(r, *cols) -> dict:
    return {c: getattr(r, c).isoformat() if hasattr(getattr(r, c), "isoformat") else getattr(r, c) for c in cols}


@app.get("/api/bot/status")
async def bot_status(db: AsyncSession = Depends(get_db), _: int = Depends(current_user)):
    row = (await db.execute(select(BotStatus).order_by(desc(BotStatus.id)).limit(1))).scalar_one_or_none()
    if row is None:
        return {"status": "STOPPED", "climate_score": None, "climate_regime": None, "circuit_breaker": "OK",
                "last_heartbeat": None, "daily_pnl": None, "open_positions_count": 0}
    return _row(row, "status", "climate_score", "climate_regime", "circuit_breaker", "last_heartbeat", "daily_pnl",
                "open_positions_count")


@app.get("/api/bot/positions")
async def bot_positions(db: AsyncSession = Depends(get_db), _: int = Depends(current_user)):
    rows = await db.execute(select(BotPosition).where(BotPosition.is_open).order_by(desc(BotPosition.entry_date)))
    return [_row(r, "id", "ticker", "entry_price", "current_price", "stop_loss", "target_1", "target_2", "quantity",
                 "pnl", "conviction", "thesis", "strategy", "entry_date", "hold_days_min", "hold_days_max")
            for r in rows.scalars()]


@app.get("/api/bot/scan-results")
async def bot_scan_results(date_: str = Query("today", alias="date"), db: AsyncSession = Depends(get_db),
                           _: int = Depends(current_user)):
    day = str(date.today()) if date_ == "today" else date_
    rows = await db.execute(select(BotScanResult).where(BotScanResult.date == day)
                            .order_by(desc(BotScanResult.fundamental_score)))
    return [_row(r, "id", "date", "ticker", "fundamental_score", "tier", "climate_score", "action", "skip_reason",
                 "conviction", "llm_thesis", "recorded_at") for r in rows.scalars()]


@app.get("/api/bot/logs")
async def bot_logs(limit: int = Query(50, ge=1, le=500), db: AsyncSession = Depends(get_db),
                   _: int = Depends(current_user)):
    rows = await db.execute(select(BotLog).order_by(desc(BotLog.timestamp)).limit(limit))
    return [_row(r, "id", "timestamp", "level", "message") for r in rows.scalars()]
