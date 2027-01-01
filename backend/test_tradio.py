"""Contract goldens: every request AlgoBot and the kept frontend make, with exact paths, fields,
status codes and error texts. They drive the real HTTP app over SQLite with a fake Supabase and a fake
Angel feed, and must pass on the old code and on the rewrite.

Only the `world` fixture knows how the backend is wired (where Supabase is called, which object talks
to Angel, how the market gate is reached).
"""
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

os.environ.setdefault("SUPABASE_ANON_KEY", "test-anon-key")

import app as appmod  # noqa: E402
import db as models  # noqa: E402
import prices  # noqa: E402
import ui  # noqa: E402
from db import Base, get_db  # noqa: E402

app = appmod.app

TOKENS = json.loads((Path(__file__).parent / "app/data/instruments.json").read_text())["tokens"]
TICKER_OF = {TOKENS[t]: t for t in ("RELIANCE", "TCS", "INFY", "SBIN")}
OPEN = {"open": True, "reason": "", "next_open": None}
CLOSED = {"open": False, "reason": "Weekend", "next_open": "2026-12-21T09:15:00+05:30"}
BOT = {"Authorization": "Bearer bot-jwt"}  # Supabase says this token is user "bot-uid"
SUPABASE_USERS = {"bot-jwt": "bot-uid", "other-jwt": "other-uid"}


class FakeAngel:
    """What the Angel SDK object answers. `down` makes every call raise, like a dead upstream."""

    def __init__(self):
        self.prices = {"RELIANCE": 2500.0, "TCS": 4000.0, "INFY": 1500.0}  # SBIN: no quote
        self.down = False

    def _check(self):
        if self.down:
            raise ConnectionError("angel down")

    def getMarketData(self, mode, exchange_tokens):
        self._check()
        rows = [
            {"symbolToken": t, "tradingSymbol": f"{TICKER_OF[t]}-EQ", "ltp": self.prices[TICKER_OF[t]]}
            for t in exchange_tokens["NSE"]
            if TICKER_OF.get(t) in self.prices
        ]
        return {"status": True, "data": {"fetched": rows, "unfetched": []}}

    def ltpData(self, exchange, trading_symbol, token):
        self._check()
        ticker = TICKER_OF[token]
        if ticker not in self.prices:
            return {"status": False, "message": "Invalid Token"}
        return {"status": True, "data": {"ltp": self.prices[ticker]}}

    def getCandleData(self, params):
        self._check()
        return {"status": True, "data": [["2026-12-18T09:15:00+05:30", 100, 110, 90, 105, 1000]]}

    def searchScrip(self, exchange, q):
        self._check()
        return {"status": True, "data": [
            {"exchange": "NSE", "tradingsymbol": "RELIANCE-EQ"},
            {"exchange": "NSE", "tradingsymbol": "RELIANCE-EQ"},
            {"exchange": "BSE", "tradingsymbol": "RELIANCE"},
        ]}


@pytest.fixture
async def world(monkeypatch):
    """SQLite + fake Supabase + fake Angel + market gate pinned open. Yields (http client, angel, gate)."""
    angel = FakeAngel()
    gate = {"status": OPEN}
    monkeypatch.setattr(prices.session, "_client", angel)
    monkeypatch.setattr(prices.session, "expires_at", time.time() + 3600)
    monkeypatch.setattr(prices, "tokens", dict(prices.tokens))
    monkeypatch.setattr(prices, "_absent", {})
    monkeypatch.setattr(prices, "market_status", lambda: gate["status"])
    monkeypatch.setattr(appmod, "SUPABASE_ANON_KEY", "test-anon-key")
    appmod._logins.clear()
    monkeypatch.setattr(ui, "_categories", {"at": 0.0, "data": None})
    monkeypatch.setattr(ui, "_closes", {})

    real_get = httpx.AsyncClient.get

    async def get_with_fake_supabase(self, url, **kw):
        if "supabase.co/auth/v1/user" not in str(url):
            return await real_get(self, url, **kw)
        jwt = kw["headers"]["Authorization"].removeprefix("Bearer ")
        if jwt in SUPABASE_USERS:
            return httpx.Response(200, json={"id": SUPABASE_USERS[jwt]})
        return httpx.Response(401, json={"msg": "bad jwt"})

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", execution_options={"schema_translate_map": {"tradio": None}})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def session():
        async with sessions() as s:
            yield s

    app.dependency_overrides[get_db] = session
    with patch.object(httpx.AsyncClient, "get", get_with_fake_supabase):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            c.angel, c.gate, c.sessions = angel, gate, sessions
            yield c
    app.dependency_overrides.clear()
    await engine.dispose()


async def buy(c, ticker="RELIANCE", qty=2, **extra):
    return await c.post("/api/trade/buy", headers=BOT, json={"ticker": ticker, "quantity": qty, **extra})


async def sell(c, ticker="RELIANCE", qty=1, **extra):
    return await c.post("/api/trade/sell", headers=BOT, json={"ticker": ticker, "quantity": qty, **extra})


# ── /health ──────────────────────────────────────────────────────────────────

async def test_health(world):
    r = await world.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


# ── Supabase JWT auth ────────────────────────────────────────────────────────

async def test_auth_header_missing_is_422(world):
    assert (await world.get("/api/portfolio")).status_code == 422


async def test_auth_not_bearer_is_401(world):
    r = await world.get("/api/portfolio", headers={"Authorization": "Token abc"})
    assert (r.status_code, r.json()) == (401, {"detail": "Missing or invalid Authorization header"})


async def test_auth_bad_jwt_is_401(world):
    r = await world.get("/api/portfolio", headers={"Authorization": "Bearer nope"})
    assert (r.status_code, r.json()) == (401, {"detail": "Invalid token"})


async def test_auth_provisions_user_with_100000(world):
    r = await world.get("/api/portfolio", headers=BOT)
    assert r.status_code == 200
    assert r.json()["available_balance"] == 100000.0
    again = await world.get("/api/portfolio", headers=BOT)  # second login reuses the same user
    assert again.json()["available_balance"] == 100000.0
    assert (await world.get("/api/user/profile", headers=BOT)).json()["username"] == "bot-uid"


async def test_auth_asks_supabase_once_per_token_until_it_expires(world, monkeypatch):
    import base64
    def jwt(exp):
        body = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
        return f"h.{body}.s"
    live, dead = jwt(time.time() + 3600), jwt(time.time() - 1)
    monkeypatch.setitem(SUPABASE_USERS, live, "bot-uid")
    monkeypatch.setitem(SUPABASE_USERS, dead, "bot-uid")
    asks = []
    real = httpx.AsyncClient.get

    async def counting(self, url, **kw):
        if "supabase.co" in str(url):
            asks.append(kw["headers"]["Authorization"])
        return await real(self, url, **kw)

    monkeypatch.setattr(httpx.AsyncClient, "get", counting)
    for token in (live, live, live, dead, dead):
        assert (await world.get("/api/orders", headers={"Authorization": f"Bearer {token}"})).status_code == 200
    assert asks.count(f"Bearer {live}") == 1 and asks.count(f"Bearer {dead}") == 2


async def test_health_reports_memory_prices_and_session(world):
    h = (await world.get("/health")).json()
    assert h["angel_session"] == "ready" and set(h["prices"]) == {"requests", "tickers_failed", "last_total_s"}
    assert "rss_mb" in h["memory"]


# ── GET /api/portfolio ───────────────────────────────────────────────────────

async def test_portfolio_empty(world):
    r = await world.get("/api/portfolio", headers=BOT)
    assert r.json() == {
        "available_balance": 100000.0, "total_invested": 0, "total_current_value": 0,
        "total_unrealized_pnl": 0.0, "total_unrealized_pnl_pct": 0.0, "total_realized_pnl": 0.0, "holdings": [],
    }


async def test_portfolio_after_buy_and_price_move(world):
    await buy(world, "RELIANCE", 2)
    world.angel.prices["RELIANCE"] = 2600.0
    r = await world.get("/api/portfolio", headers=BOT)
    assert r.json() == {
        "available_balance": 95000.0, "total_invested": 5000.0, "total_current_value": 5200.0,
        "total_unrealized_pnl": 200.0, "total_unrealized_pnl_pct": 4.0, "total_realized_pnl": 0.0,
        "holdings": [{
            "ticker": "RELIANCE", "quantity": 2, "avg_buy_price": 2500.0, "current_price": 2600.0,
            "invested_value": 5000.0, "current_value": 5200.0, "unrealized_pnl": 200.0,
            "unrealized_pnl_pct": 4.0, "error": None,
        }],
    }


async def test_portfolio_holding_without_price_has_null_price_and_error(world):
    # SBIN is held but the feed has no quote for it: the holding says so instead of inventing a price.
    async with world.sessions() as s, s.begin():
        s.add(models.User(clerk_id="bot-uid", username="bot-uid", virtual_balance=1000))
        await s.flush()
        s.add(models.Portfolio(user_id=1, ticker_symbol="SBIN", total_quantity=3, avg_buy_price=800))
    h = (await world.get("/api/portfolio", headers=BOT)).json()["holdings"][0]
    assert h["ticker"] == "SBIN" and h["quantity"] == 3 and h["avg_buy_price"] == 800.0
    assert h["current_price"] is None and h["current_value"] is None and h["unrealized_pnl"] is None
    assert h["invested_value"] == 2400.0
    assert h["error"] == "Ticker missing from batch quote response"


# ── GET /api/orders ──────────────────────────────────────────────────────────

async def test_orders_newest_first_with_exact_fields(world):
    await buy(world, "RELIANCE", 2, trade_reason="MOMENTUM")
    world.angel.prices["RELIANCE"] = 2600.0
    await sell(world, "RELIANCE", 1)
    orders = (await world.get("/api/orders", headers=BOT)).json()
    assert [o["side"] for o in orders] == ["SELL", "BUY"]
    sell_o, buy_o = orders
    assert set(sell_o) == {"order_id", "ticker", "side", "quantity", "execution_price", "realized_pnl",
                           "status", "trade_reason", "timestamp"}
    assert (sell_o["ticker"], sell_o["quantity"], sell_o["execution_price"]) == ("RELIANCE", 1, 2600.0)
    assert (sell_o["realized_pnl"], sell_o["status"], sell_o["trade_reason"]) == (100.0, "EXECUTED", None)
    assert (buy_o["realized_pnl"], buy_o["trade_reason"], buy_o["execution_price"]) == (None, "MOMENTUM", 2500.0)
    datetime.fromisoformat(buy_o["timestamp"])


async def test_orders_limit_offset_and_bounds(world):
    for _ in range(3):
        await buy(world, "RELIANCE", 1)
    assert len((await world.get("/api/orders?limit=2", headers=BOT)).json()) == 2
    assert len((await world.get("/api/orders?limit=2&offset=2", headers=BOT)).json()) == 1
    assert (await world.get("/api/orders?limit=0", headers=BOT)).status_code == 422
    assert (await world.get("/api/orders?limit=501", headers=BOT)).status_code == 422


async def test_orders_are_per_user(world):
    await buy(world)
    other = {"Authorization": "Bearer other-jwt"}
    assert (await world.get("/api/orders", headers=other)).json() == []


# ── GET /api/market/multi-price ──────────────────────────────────────────────

async def test_multi_price_mixed_results_with_per_ticker_errors(world):
    r = await world.get("/api/market/multi-price?tickers=reliance, TCS,SBIN,NOPE123")
    assert r.status_code == 200
    p = r.json()["prices"]
    assert list(p) == ["RELIANCE", "TCS", "SBIN", "NOPE123"]
    assert p["RELIANCE"]["price"] == 2500.0 and p["RELIANCE"]["error"] is None
    datetime.fromisoformat(p["RELIANCE"]["as_of"])
    assert p["TCS"]["price"] == 4000.0
    assert p["SBIN"] == {"price": None, "as_of": None, "error": "Ticker missing from batch quote response"}
    assert p["NOPE123"]["price"] is None and p["NOPE123"]["as_of"] is None
    assert p["NOPE123"]["error"].startswith("Symbol")  # "Symbol not found on NSE" or "Symbol lookup unavailable: …"


async def test_multi_price_empty_list(world):
    assert (await world.get("/api/market/multi-price?tickers=,")).json() == {"prices": {}}


async def test_multi_price_requires_tickers_param(world):
    assert (await world.get("/api/market/multi-price")).status_code == 422


async def test_multi_price_upstream_down_reports_error_per_ticker_not_5xx(world):
    world.angel.down = True
    r = await world.get("/api/market/multi-price?tickers=RELIANCE")
    assert r.status_code == 200
    assert r.json()["prices"]["RELIANCE"]["price"] is None
    assert "angel down" in r.json()["prices"]["RELIANCE"]["error"]


# ── POST /api/trade/buy ──────────────────────────────────────────────────────

async def test_buy_golden(world):
    r = await buy(world, "reliance ", 2)
    assert r.status_code == 200
    body = r.json()
    assert body == {"order_id": body["order_id"], "ticker": "RELIANCE", "quantity": 2,
                    "execution_price": 2500.0, "total_cost": 5000.0, "new_balance": 95000.0}
    assert isinstance(body["order_id"], int)


async def test_buy_averages_cost_across_fills(world):
    await buy(world, "RELIANCE", 1)
    world.angel.prices["RELIANCE"] = 2700.0
    await buy(world, "RELIANCE", 1)
    h = (await world.get("/api/portfolio", headers=BOT)).json()["holdings"][0]
    assert (h["quantity"], h["avg_buy_price"]) == (2, 2600.0)


async def test_buy_insufficient_balance_is_400(world):
    r = await buy(world, "RELIANCE", 41)  # 41 × 2500 = 102,500 > 100,000
    assert (r.status_code, r.json()) == (400, {"detail": {
        "error": "Insufficient balance", "required": 102500.0, "available": 100000.0}})
    assert (await world.get("/api/orders", headers=BOT)).json() == []


async def test_buy_market_closed_is_400(world):
    world.gate["status"] = CLOSED
    r = await buy(world)
    assert (r.status_code, r.json()) == (400, {"detail": {
        "error": "Market closed", "reason": "Weekend", "next_open": "2026-12-21T09:15:00+05:30"}})


async def test_buy_without_quote_is_503_and_changes_nothing(world):
    r = await buy(world, "SBIN", 1)
    assert r.status_code == 503
    d = r.json()["detail"]
    assert (d["error"], d["ticker"]) == ("Market data unavailable", "SBIN") and d["reason"]
    assert (await world.get("/api/portfolio", headers=BOT)).json()["available_balance"] == 100000.0


async def test_buy_unknown_symbol_is_503(world):
    r = await buy(world, "NOPE123", 1)
    assert r.status_code == 503 and r.json()["detail"]["error"] == "Market data unavailable"


@pytest.mark.parametrize("body", [
    {"ticker": "RELIANCE", "quantity": 0}, {"ticker": "RELIANCE", "quantity": -1},
    {"ticker": "", "quantity": 1}, {"ticker": "X" * 21, "quantity": 1}, {"quantity": 1},
    {"ticker": "RELIANCE", "quantity": 1, "trade_reason": "BECAUSE"},
])
async def test_trade_bad_body_is_422(world, body):
    assert (await world.post("/api/trade/buy", headers=BOT, json=body)).status_code == 422


# ── POST /api/trade/sell ─────────────────────────────────────────────────────

async def test_sell_golden_and_pnl_reconciles(world):
    await buy(world, "RELIANCE", 2)
    world.angel.prices["RELIANCE"] = 2600.0
    r = await sell(world, "RELIANCE", 1)
    body = r.json()
    assert r.status_code == 200
    assert body == {"order_id": body["order_id"], "ticker": "RELIANCE", "quantity": 1,
                    "execution_price": 2600.0, "proceeds": 2600.0, "realized_pnl": 100.0, "new_balance": 97600.0}
    p = (await world.get("/api/portfolio", headers=BOT)).json()
    assert p["total_realized_pnl"] == 100.0 and p["holdings"][0]["quantity"] == 1
    # cash + cost of what is still held − realized P&L = the starting 100,000
    assert p["available_balance"] + p["total_invested"] - p["total_realized_pnl"] == 100000.0


async def test_sell_all_removes_the_holding(world):
    await buy(world, "RELIANCE", 2)
    await sell(world, "RELIANCE", 2)
    p = (await world.get("/api/portfolio", headers=BOT)).json()
    assert p["holdings"] == [] and p["available_balance"] == 100000.0


async def test_sell_without_position_is_400(world):
    r = await sell(world, "TCS")
    assert (r.status_code, r.json()) == (400, {"detail": {"error": "No position found", "ticker": "TCS"}})


async def test_sell_more_than_held_is_400(world):
    await buy(world, "RELIANCE", 2)
    r = await sell(world, "RELIANCE", 3)
    assert (r.status_code, r.json()) == (400, {"detail": {
        "error": "Insufficient holdings", "requested": 3, "available": 2}})


async def test_sell_market_closed_is_400(world):
    await buy(world, "RELIANCE", 1)
    world.gate["status"] = CLOSED
    assert (await sell(world)).json()["detail"]["error"] == "Market closed"


async def test_sell_without_quote_is_503_and_keeps_the_holding(world):
    async with world.sessions() as s, s.begin():
        s.add(models.User(clerk_id="bot-uid", username="bot-uid", virtual_balance=1000))
        await s.flush()
        s.add(models.Portfolio(user_id=1, ticker_symbol="SBIN", total_quantity=3, avg_buy_price=800))
    r = await sell(world, "SBIN", 1)
    assert r.status_code == 503 and r.json()["detail"]["error"] == "Market data unavailable"
    assert (await world.get("/api/portfolio", headers=BOT)).json()["holdings"][0]["quantity"] == 3


# ── Kept frontend calls ──────────────────────────────────────────────────────

async def test_market_status_is_the_gate_state(world):
    world.gate["status"] = CLOSED
    assert (await world.get("/api/market/status")).json() == CLOSED


async def test_history_candles(world):
    r = await world.get("/api/market/history?ticker=RELIANCE&period=5d")
    ts = int(datetime(2026, 12, 18, 9, 15, tzinfo=timezone.utc).timestamp()) - 5 * 3600 - 1800
    assert r.json() == {"ticker": "RELIANCE", "period": "5d", "interval": "FIFTEEN_MINUTE", "candles": [
        {"time": ts, "open": 100.0, "high": 110.0, "low": 90.0, "close": 105.0, "volume": 1000}]}


async def test_history_errors(world):
    assert (await world.get("/api/market/history?ticker=RELIANCE&period=9y")).status_code == 400
    r = await world.get("/api/market/history?ticker=NOPE123")
    assert (r.status_code, r.json()) == (404, {"detail": {"error": "Symbol not found", "ticker": "NOPE123"}})


async def test_search_dedupes_and_keeps_nse_only(world):
    r = await world.get("/api/market/search?q=reli")
    assert r.json() == {"results": [{"ticker": "RELIANCE", "name": "Reliance", "exchange": "NSE"}]}
    assert (await world.get("/api/market/search?q=r")).status_code == 422


async def test_watchlist_add_list_duplicate_remove(world):
    h = BOT
    assert (await world.get("/api/watchlist", headers=h)).json() == {"tickers": []}
    r = await world.post("/api/watchlist", headers=h, json={"ticker": " tcs "})
    assert (r.status_code, r.json()) == (201, {"ticker": "TCS"})
    await world.post("/api/watchlist", headers=h, json={"ticker": "INFY"})
    assert (await world.get("/api/watchlist", headers=h)).json() == {"tickers": ["TCS", "INFY"]}
    dup = await world.post("/api/watchlist", headers=h, json={"ticker": "TCS"})
    assert (dup.status_code, dup.json()) == (409, {"detail": "TCS is already in your watchlist"})
    assert (await world.delete("/api/watchlist/tcs", headers=h)).status_code == 204
    gone = await world.delete("/api/watchlist/TCS", headers=h)
    assert (gone.status_code, gone.json()) == (404, {"detail": "TCS not in your watchlist"})
    assert (await world.post("/api/watchlist", headers=h, json={"ticker": "  "})).json() == {"detail": "Ticker cannot be empty"}


async def test_profile_and_username(world):
    assert (await world.get("/api/user/profile", headers=BOT)).json() == {"username": "bot-uid", "goal": None}
    r = await world.patch("/api/user/username", headers=BOT, json={"username": " Algo_Bot1 "})
    assert (r.status_code, r.json()) == (200, {"username": "Algo_Bot1"})
    bad = await world.patch("/api/user/username", headers=BOT, json={"username": "no spaces!"})
    assert (bad.status_code, bad.json()) == (400, {"detail": "Username must be 3–20 characters: letters, numbers, underscores only"})
    other = {"Authorization": "Bearer other-jwt"}
    taken = await world.patch("/api/user/username", headers=other, json={"username": "Algo_Bot1"})
    assert (taken.status_code, taken.json()) == (409, {"detail": "Username already taken"})


async def test_bot_pages_read_the_bot_tables_behind_login(world):
    assert (await world.get("/api/bot/status")).status_code == 422  # no token, no data (B8)
    assert (await world.get("/api/bot/status", headers=BOT)).json() == {
        "status": "STOPPED", "climate_score": None, "climate_regime": None, "circuit_breaker": "OK",
        "last_heartbeat": None, "daily_pnl": None, "open_positions_count": 0}
    assert (await world.get("/api/bot/positions", headers=BOT)).json() == []
    assert (await world.get("/api/bot/scan-results", headers=BOT)).json() == []
    assert (await world.get("/api/bot/logs", headers=BOT)).json() == []
    when = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)
    today = str(datetime.now().date())
    async with world.sessions() as s, s.begin():
        s.add(models.BotStatus(status="RUNNING", climate_score=7, climate_regime="BULL", last_heartbeat=when,
                               daily_pnl=12.5, open_positions_count=1))
        s.add(models.BotPosition(ticker="TCS", entry_price=4000, quantity=2, entry_date=when, thesis="t"))
        s.add(models.BotPosition(ticker="OLD", entry_price=1, quantity=1, is_open=False))
        s.add(models.BotScanResult(date=today, ticker="TCS", fundamental_score=80, action="BOUGHT", recorded_at=when))
        s.add(models.BotLog(timestamp=when, level="TRADE", message="bought TCS"))
    st = (await world.get("/api/bot/status", headers=BOT)).json()
    assert (st["status"], st["climate_score"], st["daily_pnl"], st["open_positions_count"]) == ("RUNNING", 7, 12.5, 1)
    datetime.fromisoformat(st["last_heartbeat"])
    pos = (await world.get("/api/bot/positions", headers=BOT)).json()
    assert [p["ticker"] for p in pos] == ["TCS"]
    assert set(pos[0]) == {"id", "ticker", "entry_price", "current_price", "stop_loss", "target_1", "target_2",
                           "quantity", "pnl", "conviction", "thesis", "strategy", "entry_date", "hold_days_min",
                           "hold_days_max"}
    scan = (await world.get("/api/bot/scan-results", headers=BOT)).json()
    assert [(r["ticker"], r["action"]) for r in scan] == [("TCS", "BOUGHT")]
    assert (await world.get("/api/bot/scan-results?date=2000-01-01", headers=BOT)).json() == []
    logs = (await world.get("/api/bot/logs?limit=5", headers=BOT)).json()
    assert [(l["level"], l["message"]) for l in logs] == [("TRADE", "bought TCS")]
    assert (await world.get("/api/bot/logs?limit=0", headers=BOT)).status_code == 422


# ── db.py: the frozen schema and the session ─────────────────────────────────

import db  # noqa: E402
from sqlalchemy import select  # noqa: E402

SCHEMA_GOLDEN = {
    "tradio.bot_logs": "id:INTEGER! timestamp:DATETIME! level:VARCHAR! message:TEXT!",
    "tradio.bot_positions": "id:INTEGER! ticker:VARCHAR! entry_price:FLOAT! current_price:FLOAT stop_loss:FLOAT target_1:FLOAT target_2:FLOAT quantity:INTEGER! pnl:FLOAT conviction:FLOAT thesis:TEXT strategy:VARCHAR! entry_date:DATETIME hold_days_min:INTEGER hold_days_max:INTEGER is_open:BOOLEAN! updated_at:DATETIME!",
    "tradio.bot_scan_results": "id:INTEGER! date:VARCHAR! ticker:VARCHAR! fundamental_score:FLOAT tier:VARCHAR climate_score:INTEGER action:VARCHAR! skip_reason:VARCHAR conviction:FLOAT llm_thesis:TEXT recorded_at:DATETIME!",
    "tradio.bot_status": "id:INTEGER! status:VARCHAR! climate_score:INTEGER climate_regime:VARCHAR circuit_breaker:VARCHAR! last_heartbeat:DATETIME daily_pnl:FLOAT open_positions_count:INTEGER!",
    "tradio.users": "id:INTEGER! clerk_id:VARCHAR username:VARCHAR! virtual_balance:NUMERIC! goal:VARCHAR",
    "tradio.orders": "id:INTEGER! user_id:INTEGER! ticker_symbol:VARCHAR! order_side:ENUM! quantity:INTEGER! execution_price:NUMERIC! realized_pnl:NUMERIC status:ENUM! trade_reason:ENUM timestamp:DATETIME!",
    "tradio.portfolio": "id:INTEGER! user_id:INTEGER! ticker_symbol:VARCHAR! total_quantity:INTEGER! avg_buy_price:NUMERIC!",
    "tradio.watchlist": "id:INTEGER! user_id:INTEGER! ticker_symbol:VARCHAR! added_at:DATETIME!",
}


# ── Web-UI-only routes (ui.py) ───────────────────────────────────────────────

async def test_ui_categories_quotes_and_price(world):
    world.angel.prices.update(TCS=4400.0)   # FakeAngel rows carry no prev close: change is 0 for all
    cats = (await world.get("/api/market/categories")).json()
    assert set(cats) == {"gainers", "losers", "active", "stable"}
    assert {s["ticker"] for s in cats["gainers"]} <= {"RELIANCE", "TCS", "INFY"}
    assert cats["gainers"][0].keys() == {"ticker", "name", "price", "change", "change_pct", "volume"}
    q = (await world.get("/api/market/quotes?tickers=tcs,SBIN")).json()
    assert q == {"prices": {"TCS": {"ticker": "TCS", "price": 4400.0, "change_pct": 0.0}}}
    p = (await world.get("/api/market/price?ticker=infy")).json()
    assert (p["ticker"], p["price"], p["cached"]) == ("INFY", 1500.0, False)
    miss = await world.get("/api/market/price?ticker=SBIN")
    assert miss.status_code == 503 and miss.json()["detail"]["ticker"] == "SBIN"
    world.angel.down = True
    assert (await world.get("/api/market/categories")).json() == cats   # served from the 30 s cache
    ui._categories["at"] = 0.0
    assert (await world.get("/api/market/categories")).json() == {"gainers": [], "losers": [], "active": [], "stable": []}


def test_ui_market_lists_only_use_snapshot_symbols():
    # an unknown symbol costs an Angel symbol lookup on every refresh (shared rate limit with AlgoBot)
    assert [t for t in ui.NSE_LARGECAPS if t not in TOKENS] == []


async def test_ui_portfolio_history_replays_orders_over_daily_closes(world):
    assert (await world.get("/api/portfolio/history", headers=BOT)).json() == {"points": []}
    await buy(world, qty=2)   # 2 x 2500
    async with world.sessions() as s:   # backdate the fill to the fake candle's day (18 Dec, close 105)
        (await s.execute(select(models.Order))).scalar_one().timestamp = datetime(2026, 12, 18, 4, 0)
        await s.commit()
    pts = (await world.get("/api/portfolio/history", headers=BOT)).json()["points"]
    assert pts[0] == {"time": int(datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc).timestamp()), "value": 95210}
    assert pts[-1]["value"] == 100000   # live: 95,000 cash + 2 x 2,500 live price
    assert (await world.get("/api/portfolio/history")).status_code == 422


async def test_ui_health_score(world):
    new = (await world.get("/api/portfolio/health", headers=BOT)).json()
    assert new == {"score": 0, "label": "NEW", "breakdown": {"diversification": 0, "concentration": 0, "activity": 0, "discipline": 0}}
    await buy(world, qty=1, trade_reason="MOMENTUM")
    h = (await world.get("/api/portfolio/health", headers=BOT)).json()
    assert h == {"score": 60, "label": "DEVELOPING",
                 "breakdown": {"diversification": 5, "concentration": 5, "activity": 25, "discipline": 25}}


async def test_ui_goal(world):
    r = await world.patch("/api/user/goal", headers=BOT, json={"goal": "LEARN_BASICS"})
    assert (r.status_code, r.json()) == (200, {"goal": "LEARN_BASICS"})
    assert (await world.get("/api/user/profile", headers=BOT)).json()["goal"] == "LEARN_BASICS"
    assert (await world.patch("/api/user/goal", headers=BOT, json={"goal": "GET_RICH"})).status_code == 422


async def test_ui_coach_without_key_and_with_groq(world, monkeypatch):
    body = {"ticker": "RELIANCE", "side": "BUY", "quantity": 1, "execution_price": 2500.0, "trade_reason": "MOMENTUM",
            "portfolio_context": {"available_balance": 100000, "total_invested": 0, "total_unrealized_pnl": 0,
                                  "total_unrealized_pnl_pct": 0, "holdings": []}}
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    r = await world.post("/api/coach/feedback", headers=BOT, json=body)
    assert r.json() == {"feedback": "Add a GROQ_API_KEY to enable AI coaching feedback.", "tone": "info"}
    monkeypatch.setenv("GROQ_API_KEY", "test")
    sent, real_post = {}, httpx.AsyncClient.post

    async def fake_post(self, url, **kw):
        if "groq.com" not in str(url):
            return await real_post(self, url, **kw)
        sent.update(url=url, **kw)
        return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [{"message": {
            "content": "You have no Energy exposure yet. Keep RELIANCE under 30% of capital. Extra sentence."}}]})
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    r = await world.post("/api/coach/feedback", headers=BOT, json=body)
    assert r.json() == {"feedback": "You have no Energy exposure yet. Keep RELIANCE under 30% of capital.", "tone": "info"}
    assert "groq.com" in sent["url"] and "RELIANCE (Energy)" in sent["json"]["messages"][1]["content"]


def test_db_schema_is_frozen():
    """Tables, columns, types and nullability (`!` = NOT NULL) are what production has. Change = owner decision."""
    got = {
        t.fullname: " ".join(
            f"{c.name}:{'ENUM' if 'Enum' in repr(c.type) else str(c.type).split('(')[0]}{'' if c.nullable else '!'}"
            for c in t.columns
        )
        for t in db.Base.metadata.sorted_tables
    }
    assert got == SCHEMA_GOLDEN


def test_db_keys_and_uniques():
    t = db.Base.metadata.tables
    assert {fk.target_fullname for fk in t["tradio.portfolio"].foreign_keys} == {"tradio.users.id"}
    assert t["tradio.users"].c.username.unique and t["tradio.users"].c.clerk_id.unique
    assert any(c.name == "uq_watchlist_user_ticker" for c in t["tradio.watchlist"].constraints)


async def test_db_roundtrip_and_session_dependency(monkeypatch, tmp_path):
    """get_db yields a working session on DATABASE_URL; enums come back as enums; engine is built once."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 't.db'}")
    db.sessions.cache_clear()
    factory = db.sessions()
    assert db.sessions() is factory
    engine = factory.kw["bind"]
    engine.update_execution_options(schema_translate_map={"tradio": None})  # SQLite has no schemas
    async with engine.begin() as conn:
        await conn.run_sync(db.Base.metadata.create_all)
    async for s in db.get_db():
        u = db.User(username="u", clerk_id="uid")
        s.add(u)
        await s.flush()
        s.add(db.Order(user_id=u.id, ticker_symbol="TCS", order_side=db.OrderSide.BUY, quantity=1, execution_price=10))
        await s.commit()
        o = (await s.execute(select(db.Order))).scalar_one()
        assert (o.order_side, o.status, o.trade_reason) == (db.OrderSide.BUY, db.OrderStatus.EXECUTED, None)
        assert float(u.virtual_balance) == 100000.0
    await engine.dispose()
    db.sessions.cache_clear()


def test_db_missing_url_fails_loudly(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db.sessions.cache_clear()
    with pytest.raises(KeyError):
        db.sessions()


# ── prices.py: session, token lookup, quotes with bounded waits, market hours ─

import asyncio  # noqa: E402
import logging  # noqa: E402
from datetime import date  # noqa: E402

import prices  # noqa: E402


class Angel:
    """Fake SmartConnect for prices.py: `rows` = {token: ltp}; counts calls; `delay` blocks like a hung socket."""

    def __init__(self, rows=None):
        self.rows, self.quote_calls, self.delay, self.fail = rows or {}, [], 0, None

    def getMarketData(self, mode, ex):
        self.quote_calls.append(ex["NSE"])
        time.sleep(self.delay)
        if self.fail:
            return {"status": False, "message": self.fail}
        return {"status": True, "data": {"fetched": [
            {"symbolToken": t, "ltp": self.rows[t], "close": 99.0} for t in ex["NSE"] if t in self.rows], "unfetched": []}}

    def searchScrip(self, exchange, q):
        found = [{"exchange": "NSE", "tradingsymbol": "NEWCO-EQ", "symboltoken": "777"}] if q == "NEWCO" else []
        return {"status": True, "data": found}

    def getCandleData(self, p):
        return {"status": True, "data": [["2026-12-18T09:15:00+05:30", 100, 110, 90, 105, 1000]]}


@pytest.fixture
def angel(monkeypatch):
    a = Angel({TOKENS["RELIANCE"]: 2500.0, TOKENS["TCS"]: 4000.0})
    monkeypatch.setattr(prices.session, "_client", a)
    monkeypatch.setattr(prices.session, "expires_at", time.time() + 3600)
    monkeypatch.setattr(prices, "tokens", dict(TOKENS))
    monkeypatch.setattr(prices, "_absent", {})
    return a


def ist(y, m, d, h, mi):
    return datetime(y, m, d, h, mi, tzinfo=prices.IST)


def test_market_hours():
    assert prices.market_status(ist(2026, 12, 18, 10, 0)) == {"open": True, "reason": "", "next_open": None}
    assert prices.market_status(ist(2026, 12, 18, 9, 14))["reason"] == "Market not yet open — trading starts at 9:15 AM IST"
    s = prices.market_status(ist(2026, 12, 18, 15, 30))
    assert (s["open"], s["reason"], s["next_open"]) == (False, "Market closed — trading ended at 3:30 PM IST",
                                                         "2026-12-21T09:15:00+05:30")
    assert prices.market_status(ist(2026, 12, 19, 11, 0))["reason"] == "Market closed — Saturday"
    h = prices.market_status(ist(2026, 12, 25, 11, 0))   # Christmas, a Friday: next open skips the weekend
    assert (h["reason"], h["next_open"]) == ("Market closed — public holiday", "2026-12-28T09:15:00+05:30")


def test_holiday_table_covers_the_current_year():
    assert max(d.year for d in prices.HOLIDAYS) >= date.today().year, "add this year's NSE holidays to prices.HOLIDAYS"


async def test_quotes_are_one_batch_call_with_a_cause_for_every_miss(angel):
    q, e = await prices.get_quotes(["reliance", "TCS", "SBIN", "NOPE123"])
    assert (q["RELIANCE"]["price"], q["RELIANCE"]["prev_close"], q["TCS"]["price"]) == (2500.0, 99.0, 4000.0)
    assert e == {"SBIN": "Ticker missing from batch quote response", "NOPE123": "Symbol not found on NSE"}
    assert len(angel.quote_calls) == 1 and set(angel.quote_calls[0]) == {TOKENS["RELIANCE"], TOKENS["TCS"], TOKENS["SBIN"]}


async def test_symbol_missing_from_snapshot_is_looked_up_once(angel):
    angel.rows["777"] = 12.5
    q, _ = await prices.get_quotes(["NEWCO"])
    assert q["NEWCO"]["price"] == 12.5 and prices.tokens["NEWCO"] == "777"


async def test_quotes_are_chunked_at_50_tokens(angel, monkeypatch):
    fake = {f"S{i}": str(10000 + i) for i in range(120)}
    monkeypatch.setattr(prices, "tokens", fake)
    angel.rows = {t: 1.0 for t in fake.values()}
    q, e = await prices.get_quotes(list(fake))
    assert (len(q), len(e), [len(c) for c in angel.quote_calls]) == (120, 0, [50, 50, 20])


async def test_session_not_ready_fails_at_once_with_the_cause(monkeypatch):
    monkeypatch.setattr(prices.session, "_client", None)
    monkeypatch.setattr(prices.session, "last_error", "Angel login failed: bad totp")
    t0 = time.monotonic()
    q, e = await prices.get_quotes(["RELIANCE"])
    assert not q and e["RELIANCE"] == "Angel session not ready: Angel login failed: bad totp"
    assert time.monotonic() - t0 < 2


async def test_angel_error_message_is_reported_and_retried_once(angel):
    angel.fail = "invalid response from upstream"
    q, e = await prices.get_quotes(["RELIANCE"])
    assert not q and e["RELIANCE"] == "invalid response from upstream" and len(angel.quote_calls) == 2


async def test_a_hung_angel_call_is_cut_off_inside_the_deadline(angel, monkeypatch):
    monkeypatch.setattr(prices, "CALL_S", 0.1)
    monkeypatch.setattr(prices, "DEADLINE_S", 0.5)
    angel.delay = 1.0
    t0 = time.monotonic()
    q, e = await prices.get_quotes(["RELIANCE", "TCS"])
    assert not q and set(e) == {"RELIANCE", "TCS"} and "timed out" in e["RELIANCE"]
    assert time.monotonic() - t0 < 0.9


async def test_get_price_raises_with_ticker_and_reason(angel):
    assert await prices.get_price("tcs") == 4000.0
    with pytest.raises(prices.PriceError) as err:
        await prices.get_price("SBIN")
    assert (err.value.ticker, err.value.reason) == ("SBIN", "Ticker missing from batch quote response")


async def test_history_and_search(angel):
    h = await prices.history("RELIANCE", "1d")
    assert h["interval"] == "FIVE_MINUTE" and h["candles"][0] == {
        "time": int(ist(2026, 12, 18, 9, 15).timestamp()), "open": 100.0, "high": 110.0, "low": 90.0, "close": 105.0, "volume": 1000}
    with pytest.raises(prices.UnknownSymbol):
        await prices.history("NOPE123", "1d")
    assert await prices.search("NEWCO") == [{"ticker": "NEWCO", "name": "NEWCO", "exchange": "NSE"}]
    assert await prices.search("ZZZ") == []


async def test_keep_alive_logs_in_again_before_expiry(monkeypatch):
    s, logins = prices.Session(), []

    async def login():
        logins.append(1)

    monkeypatch.setattr(s, "login", login)
    monkeypatch.setattr(prices, "SESSION_LIFE_S", 0.05)
    monkeypatch.setattr(prices, "RELOGIN_BEFORE_S", 0)
    task = asyncio.create_task(s.keep_alive())
    await asyncio.sleep(0.2)
    task.cancel()
    assert len(logins) >= 2


def test_angel_login_payloads_never_reach_the_logs(caplog):
    lg = logging.getLogger("SmartApi")
    with caplog.at_level(logging.INFO, logger="SmartApi"):
        lg.info("request: %s", {"clientcode": "X", "password": "hunter2", "totp": "123456"})
        lg.info("quote ok")
    assert "hunter2" not in caplog.text and "quote ok" in caplog.text


# ── trade.py: fills, portfolio, orders; cash, holdings and P&L reconcile ─────

import random  # noqa: E402

import trade  # noqa: E402

START = 100_000


@pytest.fixture
async def ledger(angel, monkeypatch):
    """A SQLite session with one user holding 100,000 cash, the market open, and the fake Angel quoting
    RELIANCE 2500, TCS 4000. Yields (session, user id)."""
    monkeypatch.setattr(prices, "market_status", lambda *a: OPEN)
    monkeypatch.setattr(trade, "SLIPPAGE_BPS", 0.0)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", execution_options={"schema_translate_map": {"tradio": None}})
    async with engine.begin() as conn:
        await conn.run_sync(db.Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        u = db.User(username="u", clerk_id="uid")
        s.add(u)
        await s.commit()
        yield s, u.id
    await engine.dispose()


def reserve(pf):
    """cash + cost of what is held − realized P&L: always the starting cash."""
    return pf["available_balance"] + pf["total_invested"] - pf["total_realized_pnl"]


async def test_buy_then_sell_fills_at_the_quote_and_books_pnl(ledger, angel):
    s, uid = ledger
    b = await trade.buy(s, uid, "RELIANCE", 4, db.TradeReason.NEWS)
    assert (b["execution_price"], b["total_cost"], b["new_balance"]) == (2500.0, 10000.0, 90000.0)
    angel.rows[TOKENS["RELIANCE"]] = 2600.0
    r = await trade.sell(s, uid, "RELIANCE", 3, None)
    assert (r["execution_price"], r["proceeds"], r["realized_pnl"], r["new_balance"]) == (2600.0, 7800.0, 300.0, 97800.0)
    pf = await trade.portfolio(s, uid)
    assert pf["holdings"][0]["quantity"] == 1 and pf["total_realized_pnl"] == 300.0 and reserve(pf) == START
    o = await trade.orders(s, uid, 10, 0)
    assert [(x["side"], x["trade_reason"]) for x in o] == [("SELL", None), ("BUY", "NEWS")]


async def test_slippage_moves_buys_up_and_sells_down(ledger, monkeypatch):
    s, uid = ledger
    monkeypatch.setattr(trade, "SLIPPAGE_BPS", 10.0)   # 0.10 %
    assert (await trade.buy(s, uid, "RELIANCE", 1, None))["execution_price"] == 2502.5
    assert (await trade.sell(s, uid, "RELIANCE", 1, None))["execution_price"] == 2497.5


async def test_rejections_change_nothing(ledger, angel, monkeypatch):
    s, uid = ledger
    with pytest.raises(trade.Rejected) as e:
        await trade.buy(s, uid, "RELIANCE", 41, None)   # 102,500 > 100,000
    assert (e.value.status, e.value.detail) == (400, {"error": "Insufficient balance", "required": 102500.0, "available": 100000.0})
    with pytest.raises(trade.Rejected) as e:
        await trade.sell(s, uid, "RELIANCE", 1, None)
    assert e.value.detail == {"error": "No position found", "ticker": "RELIANCE"}
    await trade.buy(s, uid, "RELIANCE", 1, None)
    with pytest.raises(trade.Rejected) as e:
        await trade.sell(s, uid, "RELIANCE", 2, None)
    assert e.value.detail == {"error": "Insufficient holdings", "requested": 2, "available": 1}
    with pytest.raises(trade.Rejected) as e:
        await trade.buy(s, uid, "SBIN", 1, None)        # no quote: not a guess, an error
    assert (e.value.status, e.value.detail["error"], e.value.detail["ticker"]) == (503, "Market data unavailable", "SBIN")
    monkeypatch.setattr(prices, "market_status", lambda *a: CLOSED)
    with pytest.raises(trade.Rejected) as e:
        await trade.sell(s, uid, "RELIANCE", 1, None)
    assert e.value.detail == {"error": "Market closed", "reason": "Weekend", "next_open": CLOSED["next_open"]}
    pf = await trade.portfolio(s, uid)
    assert (pf["available_balance"], len(pf["holdings"]), len(await trade.orders(s, uid, 10, 0))) == (97500.0, 1, 1)


async def test_the_price_is_fetched_before_any_row_is_touched(ledger, monkeypatch):
    s, uid = ledger
    seen = []

    async def slow_quote(t):
        seen.append(s.in_transaction())   # a transaction open here would hold the row locks through the Angel call
        return 2500.0
    monkeypatch.setattr(prices, "get_price", slow_quote)
    await trade.buy(s, uid, "RELIANCE", 1, None)
    await trade.sell(s, uid, "RELIANCE", 1, None)
    assert seen == [False, False]


async def test_portfolio_without_a_quote_shows_null_and_counts_at_cost(ledger, angel):
    s, uid = ledger
    s.add(db.Portfolio(user_id=uid, ticker_symbol="SBIN", total_quantity=3, avg_buy_price=800))
    await s.commit()
    await trade.buy(s, uid, "RELIANCE", 1, None)
    angel.rows[TOKENS["RELIANCE"]] = 2600.0
    pf = await trade.portfolio(s, uid)
    sbin = next(h for h in pf["holdings"] if h["ticker"] == "SBIN")
    assert sbin["current_price"] is None and sbin["unrealized_pnl"] is None and sbin["error"]
    assert (pf["total_invested"], pf["total_current_value"], pf["total_unrealized_pnl"]) == (4900.0, 5000.0, 100.0)
    assert await trade.portfolio(s, 999) is None


async def test_random_trading_always_reconciles(ledger, angel):
    """200 random buys and sells at random 2-dp prices: holdings never go negative, and cash + cost − realized
    stays at the starting cash to within the paisa rounding of the stored average price."""
    s, uid = ledger
    rnd = random.Random(7)
    held = {"RELIANCE": 0, "TCS": 0}
    drift = 0.0   # each averaging buy may round avg_buy_price by up to half a paisa per share held
    for _ in range(200):
        t = rnd.choice(list(held))
        angel.rows[TOKENS[t]] = round(rnd.uniform(500, 3000), 2)
        qty = rnd.randint(1, 5)
        try:
            if rnd.random() < 0.55:
                await trade.buy(s, uid, t, qty, None)
                drift += 0.005 * (held[t] + qty) if held[t] else 0
                held[t] += qty
            else:
                await trade.sell(s, uid, t, qty, None)
                held[t] -= qty
        except trade.Rejected as e:
            assert e.detail["error"] in ("Insufficient balance", "No position found", "Insufficient holdings")
        pf = await trade.portfolio(s, uid)
        assert {h["ticker"]: h["quantity"] for h in pf["holdings"]} == {k: v for k, v in held.items() if v}
        assert pf["available_balance"] >= 0
        assert abs(reserve(pf) - START) <= drift + 1e-6


def test_2027_holidays_close_the_market():
    st = prices.market_status(datetime(2027, 1, 26, 11, 0, tzinfo=prices.IST))
    assert (st["open"], st["reason"]) == (False, "Market closed — public holiday")
    assert st["next_open"] == "2027-01-27T09:15:00+05:30"
