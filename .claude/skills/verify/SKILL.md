---
name: verify
description: Prove a Tradio change works before calling it done — backend tests + AlgoBot dry run, frontend typecheck/lint/build, then a local backend (SQLite + fake Angel + fake Supabase) hit with curl and driven in the browser. Use after any change to backend/ or frontend/, or when asked to "test it", "check it works", "make sure". Never touches production.
---

# Verify (Tradio)

Everything here runs locally against fakes. Production (Supabase project `etnpvqalehpzdrrzugmn`, Fly app
`tradio-backend`, Angel One) is never written to. Read `CLAUDE.md` "Production data is off limits" first.

## 0. Write the success checks first
1–3 concrete checks, e.g. "`POST /api/trade/buy` with a valid token → 200 and `/api/portfolio` shows the holding",
"AlgoBot dry run 13/13", "no console errors on /portfolio". Any change to an AlgoBot route must keep the goldens in
`backend/test_tradio.py` green **unchanged** (paths, fields, status codes, error texts are a contract).

## 1. Static gate (always; all verified 31 Dec 2026)
Backend (Python 3.12 venv in `backend/.venv`; create with
`cd backend && python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt`):
```bash
cd backend && .venv/bin/pytest -q              # 65 passed, ~5 s. SQLite + fake Angel + fake Supabase
cd backend && .venv/bin/python scripts/dry_run.py   # AlgoBot's own broker.Tradio, simulated day: "13/13 checks passed", exit 0
```
The dry run imports `broker` from `~/Documents/Algobot` (pass another path as the first argument). There is no
Python linter or type checker configured; don't add one as part of an unrelated change.

Frontend (`cd frontend`; `npm ci` if `node_modules` is missing):
```bash
npx tsc --noEmit    # exit 0
npm run lint        # eslint, exit 0
npx next build      # compiles all 12 routes; catches what tsc doesn't (server/client boundaries)
```
There are no frontend unit tests; the browser pass in step 3 is the test.

## 2. Run the backend locally (port 8000)
`uvicorn app:app` on its own will not work locally: the models use schema `tradio` (SQLite needs a translate map),
auth calls the production Supabase, and Angel needs real credentials. Use this harness instead — the same fakes the
goldens and `dry_run.py` use. Write it to a temp file (do not commit it) and run it from `backend/` in the background:

```bash
cat > "$TMPDIR/tradio_local.py" <<'PY'
# Local Tradio backend on 127.0.0.1:8000: SQLite, fake Angel (test_tradio.FakeAngel), market forced open,
# fake Supabase accepting only the TEST_JWT printed at start. Nothing leaves this machine.
import asyncio, base64, json, os, sys, tempfile, time
from unittest.mock import patch
tmp = tempfile.mkdtemp()
os.environ.update(SUPABASE_ANON_KEY="local-anon", DATABASE_URL=f"sqlite+aiosqlite:///{tmp}/tradio.db")
sys.path.insert(0, ".")
import httpx, uvicorn
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
import app as appmod, prices
from db import Base, get_db
from test_tradio import FakeAngel

JWT = "h." + base64.urlsafe_b64encode(json.dumps({"sub": "local-uid", "exp": time.time() + 86400}).encode()).decode().rstrip("=") + ".s"
real_get = httpx.AsyncClient.get

async def fake_get(self, url, **kw):
    if "supabase.co/auth/v1/user" in str(url):
        ok = kw.get("headers", {}).get("Authorization") == f"Bearer {JWT}"
        return httpx.Response(200 if ok else 401, json={"id": "local-uid"} if ok else {"msg": "bad jwt"})
    return await real_get(self, url, **kw)

async def main():
    prices.session._client, prices.session.expires_at = FakeAngel(), time.time() + 86400
    prices.session.keep_alive = lambda: asyncio.sleep(86400)   # never log in to real Angel
    prices.market_status = lambda: {"open": True, "reason": "", "next_open": None}
    engine = create_async_engine(os.environ["DATABASE_URL"], execution_options={"schema_translate_map": {"tradio": None}})
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async def session():
        async with maker() as s:
            yield s
    appmod.app.dependency_overrides[get_db] = session
    print(f"TEST_JWT={JWT}", flush=True)
    with patch.object(httpx.AsyncClient, "get", fake_get):
        await uvicorn.Server(uvicorn.Config(appmod.app, host="127.0.0.1", port=8000, log_level="warning")).serve()

asyncio.run(main())
PY
cd backend && .venv/bin/python "$TMPDIR/tradio_local.py" > "$TMPDIR/tradio_local.log" 2>&1 &
sleep 3; grep TEST_JWT "$TMPDIR/tradio_local.log"
```
Fake Angel prices: RELIANCE 2500, TCS 4000, INFY 1500; SBIN resolves but has no quote. Every user starts with
₹1,00,000. Slippage is 0 unless you export `PAPER_SLIPPAGE_BPS`. To test "market closed" or "Angel down", edit the
two `prices.*` lines (or set `FakeAngel().down = True`). The test account is the fake JWT above — there are no real
test credentials, and never use the owner's or AlgoBot's Supabase login.

## 3a. Curl the API (happy path, auth failure, bad input)
```bash
B=http://127.0.0.1:8000; T=$(grep TEST_JWT "$TMPDIR/tradio_local.log" | cut -d= -f2); H="Authorization: Bearer $T"
c(){ curl -s -w "\n%{http_code}\n" "$@"; }
c $B/health                                                   # 200 {"status":"ok",...,"angel_session":"ready"}
c "$B/api/market/multi-price?tickers=RELIANCE,SBIN,NOPE"     # 200; SBIN/NOPE have price null + error text
c -H "$H" $B/api/portfolio                                    # 200, available_balance 100000.0
c -H "$H" -H 'Content-Type: application/json' -d '{"ticker":"RELIANCE","quantity":2}' $B/api/trade/buy   # 200, new_balance 95000.0
c -H "$H" -H 'Content-Type: application/json' -d '{"ticker":"RELIANCE","quantity":1}' $B/api/trade/sell  # 200, realized_pnl 0.0
c -H "$H" "$B/api/orders?limit=5"                             # 200, newest first
# auth failures
c $B/api/portfolio                                            # 422 (Authorization header missing)
c -H "Authorization: Bearer wrong" $B/api/portfolio           # 401 {"detail":"Invalid token"}
# bad input / rejections
c -H "$H" -H 'Content-Type: application/json' -d '{"ticker":"RELIANCE","quantity":0}' $B/api/trade/buy       # 422
c -H "$H" -H 'Content-Type: application/json' -d '{"ticker":"RELIANCE","quantity":100000}' $B/api/trade/buy  # 400 Insufficient balance
c -H "$H" -H 'Content-Type: application/json' -d '{"ticker":"INFY","quantity":1}' $B/api/trade/sell          # 400 No position found
c "$B/api/market/history?ticker=RELIANCE&period=bogus"        # 400 Invalid period
```
All of the above were run on 24 Dec 2026 and returned exactly those codes. Other routes: `/api/market/status|search|history`,
`/api/watchlist` (GET/POST/DELETE), `/api/user/profile`, `PATCH /api/user/username`, `/api/bot/status|positions|scan-results|logs`
(all behind login except `/health` and `/api/market/*`).

## 3b. Drive the frontend (port 3000)
```bash
cd frontend && NEXT_PUBLIC_API_URL=http://127.0.0.1:8000 npx next dev -p 3000   # background
```
Leave `NEXT_PUBLIC_SUPABASE_*` **unset** so the browser never talks to the production Supabase. Sign-in is pure
Supabase, so instead of signing in, open `http://localhost:3000/` in the built-in browser and seed a session with
`javascript_tool` (it uses the fake JWT; the placeholder Supabase URL makes the storage key `sb-placeholder-auth-token`):
```js
const jwt = "<TEST_JWT>";
localStorage.setItem("sb-placeholder-auth-token", JSON.stringify({access_token: jwt, refresh_token: "local",
  token_type: "bearer", expires_in: 86400, expires_at: Math.floor(Date.now()/1000) + 86400,
  user: {id: "local-uid", aud: "authenticated", role: "authenticated", email: "local@test"}}));
location.href = "/dashboard";
```
Key flows (check each with `get_page_text` / screenshot, then `read_console_messages` onlyErrors). This is the
original UI restored on 1 Jan 2027: terminal-style labels, left sidebar, bottom status bar.
1. `/dashboard` — first visit shows the onboarding tour (click **SKIP** via `find`; it is remembered in localStorage),
   then PORTFOLIO_HEALTH, MARKET_OVERVIEW tabs (TOP_GAINERS…, from `/api/market/categories`), WATCHLIST_PRIMARY with
   prices refreshing every 5 s (`/api/market/quotes`).
2. `/stock/RELIANCE` — ₹2,500.00, chart (AREA/CANDLE, 1d…1y), enter QTY → `_EXECUTE_BUY` → "why this trade" reasons →
   AI_COACH card (locally: "Add a GROQ_API_KEY…") → EXECUTE BUY → "✓ BOUGHT 2 RELIANCE @ ₹2,500.00", balance drops.
3. `/portfolio` — CASH LEFT / INVESTED / PROFIT, PORTFOLIO_VALUE chart (needs ≥2 points: the fake candle is dated
   18 Dec 2026, so backdate the local order with `sqlite3 <tmp>/tradio.db "update orders set timestamp='2026-12-18 04:00:00'"`),
   HOLDINGS_/ORDERS_ tabs.
4. `/bot` — BOT_MONITOR renders "bot offline" with empty panels against an empty DB.
Edge: a ticker with no quote (SBIN) shows its error, not ₹0. All four flows verified this way on 1 Jan 2027.

## 4. Report and clean up
PASS/FAIL per success check with evidence (test counts, status codes, page text). Say what you did not verify
(real Angel quotes, real Supabase login, Postgres row locks — SQLite ignores `FOR UPDATE`; Linux `/health`
memory numbers are `null` on macOS). Stop the two servers you started (by their PIDs) and reset the viewport.

## Never trigger
- **Real money or broker orders.** Tradio is paper-only, but its Angel One credentials belong to a real brokerage
  account: never log in to Angel from here, never call any Angel order/trade API, never add one.
- **Production data.** No writes, migrations, seeds or load tests against the Supabase project
  (`DATABASE_URL` from Fly/Vercel/GitHub) — it is shared with AlgoBot. No curl/trade calls with a real JWT at
  `tradio-backend.fly.dev`. Read-only `GET /health` and `fly logs` are fine.
- **Outgoing emails or messages.** Don't trigger Supabase sign-up/reset emails (no real addresses in the sign-in
  form), and don't send anything through AlgoBot's Telegram/alerting.
- **Deploys.** No push to `main` (it deploys to Fly via GitHub Actions), no `flyctl deploy`, no `vercel deploy`, no
  `gh workflow run` (the instruments workflow commits to main and redeploys). Deploying follows `CLAUDE.md` only when a task says so.
- **Secrets.** Never write a `.env`, print, or ask for any secret; all of them live in Fly.io, Vercel and GitHub.
