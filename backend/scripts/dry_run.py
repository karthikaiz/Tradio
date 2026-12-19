"""Dry run: AlgoBot's own broker.Tradio drives this backend over real HTTP through a simulated trading day.
Everything outside is fake: Supabase (login + JWT check), Angel (moving prices) and the DB (a SQLite file).
Run from backend/:  .venv/bin/python scripts/dry_run.py [path/to/Algobot]"""
import asyncio
import base64
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn

BACKEND = Path(__file__).resolve().parent.parent
ALGOBOT = Path(sys.argv[1] if len(sys.argv) > 1 else "~/Documents/Algobot").expanduser()
TMP = Path(tempfile.mkdtemp())
os.environ.update(SUPABASE_ANON_KEY="dry-run-anon", DATABASE_URL=f"sqlite+aiosqlite:///{TMP}/tradio.db",
                  DATA_DIR=str(TMP), TRADIO_BASE_URL="http://127.0.0.1:8791", TRADIO_BOT_EMAIL="bot@x", TRADIO_BOT_PASSWORD="x")
sys.path[:0] = [str(BACKEND), str(ALGOBOT)]

import app as appmod  # noqa: E402
import broker  # noqa: E402
import prices  # noqa: E402
from db import Base, get_db  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402
from test_tradio import FakeAngel  # noqa: E402  (the same fake Angel the goldens use)

JWT = ".".join(["h", base64.urlsafe_b64encode(json.dumps({"sub": "bot-uid", "exp": time.time() + 3600}).encode()).decode().rstrip("="), "s"])
OPEN = {"open": True, "reason": "", "next_open": None}
real_get = httpx.AsyncClient.get


async def fake_supabase_user(self, url, **kw):
    if "supabase.co/auth/v1/user" in str(url):
        return httpx.Response(200, json={"id": "bot-uid"})
    return await real_get(self, url, **kw)


def route(request: httpx.Request) -> httpx.Response:
    """AlgoBot's client: Supabase password grant is faked, everything else is real HTTP to the local backend."""
    return httpx.Response(200, json={"access_token": JWT, "refresh_token": "r"})


class Router(httpx.AsyncBaseTransport):
    def __init__(self):
        self.real, self.fake = httpx.AsyncHTTPTransport(), httpx.MockTransport(route)

    async def handle_async_request(self, request):
        return await (self.fake if request.url.host.endswith("supabase.co") else self.real).handle_async_request(request)


checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name} {detail}")


async def day(angel):
    bot = broker.Tradio(lambda: True, db_path=TMP / "orders.db", transport=Router())
    await bot.login()
    p = await bot.portfolio()
    check("login + empty portfolio", p["available_balance"] == 100000 and p["holdings"] == [], str(p["available_balance"]))

    px, errs = await bot.prices(["RELIANCE", "TCS", "INFY", "SBIN"])
    check("prices: 3 priced, SBIN reported as an error", set(px) == {"RELIANCE", "TCS", "INFY"} and "SBIN" in errs, f"{px} {errs}")

    f1 = await bot.buy("RELIANCE", 10, "dry run")
    f2 = await bot.buy("TCS", 5, "dry run")
    check("buys fill at live price + slippage", f1.price >= 2500 and f2.price >= 4000, f"{f1.price} {f2.price}")
    try:
        await bot.buy("INFY", 1000, "too big")
        check("insufficient cash is a clean reject", False)
    except broker.Rejected as e:
        check("insufficient cash is a clean reject", "nsufficient" in str(e), str(e)[-80:])
    try:
        await bot.sell("INFY", 1, "not held")
        check("selling an unheld ticker is a clean reject", False)
    except broker.Rejected as e:
        check("selling an unheld ticker is a clean reject", True, str(e)[-80:])

    angel.prices.update(RELIANCE=2600.0, TCS=3900.0)  # the market moves
    p = await bot.portfolio()
    held = {h["ticker"]: h for h in p["holdings"]}
    check("portfolio revalued at the new prices", held["RELIANCE"]["current_price"] == 2600.0 and held["TCS"]["current_price"] == 3900.0)

    s1 = await bot.sell("RELIANCE", 4, "partial")
    s2 = await bot.sell("TCS", 5, "exit")
    check("realized P&L: RELIANCE gain, TCS loss", s1.realized_pnl > 0 and s2.realized_pnl < 0, f"{s1.realized_pnl} {s2.realized_pnl}")

    p = await bot.portfolio()
    orders = await bot.orders()
    cost = sum(h["quantity"] * h["avg_buy_price"] for h in p["holdings"])
    check("cash + cost - realized = 100,000 (half a paisa per share)", abs(p["available_balance"] + cost - p["total_realized_pnl"] - 100000) < 0.01 * 6,
          f"{p['available_balance'] + cost - p['total_realized_pnl']:.2f}")
    check("TCS closed, RELIANCE has 6 left", [(h["ticker"], h["quantity"]) for h in p["holdings"]] == [("RELIANCE", 6)])
    check("orders journal: 4 executed, newest first", len(orders) == 4 and all(o["status"] == "EXECUTED" for o in orders) and orders[0]["side"] == "SELL", str([o["side"] for o in orders]))
    check("AlgoBot's own journal: 4 FILLED, nothing live", len(bot.journal("FILLED")) == 4 and not bot.journal("PLANNED", "SUBMITTED", "UNKNOWN"))

    angel.down = True  # Angel dies mid-day: a buy must be rejected with 503, not filled at a guess
    try:
        await bot.buy("INFY", 1, "angel down")
        check("Angel down: buy rejected, nothing filled", False)
    except broker.Rejected as e:
        check("Angel down: buy rejected, nothing filled", "503" in str(e), str(e)[-100:])
    angel.down = False
    check("health reports alive", "ok" in (await bot.probe_health()).lower())
    print(f"\n{sum(checks)}/{len(checks)} checks passed")


async def main():
    angel = FakeAngel()
    prices.session._client, prices.session.expires_at = angel, time.time() + 3600
    prices.market_status = lambda: OPEN
    prices.session.keep_alive = lambda: asyncio.sleep(3600)  # no real Angel login in a dry run
    engine = create_async_engine(os.environ["DATABASE_URL"], execution_options={"schema_translate_map": {"tradio": None}})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def session():
        async with sessions() as s:
            yield s

    appmod.app.dependency_overrides[get_db] = session
    server = uvicorn.Server(uvicorn.Config(appmod.app, host="127.0.0.1", port=8791, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    try:
        with patch.object(httpx.AsyncClient, "get", fake_supabase_user):
            await day(angel)
    finally:
        server.should_exit = True
        await task
    sys.exit(0 if all(checks) else 1)


asyncio.run(main())
