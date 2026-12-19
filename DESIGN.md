# DESIGN — the target Tradio (one page)

Rule for every line: *does a user or AlgoBot need it to paper-trade correctly?* Inputs: `FEATURES.md` (what exists),
`HEALTH.md` (what failed). The API AlgoBot uses and the DB schema do not change.

## Backend: 5 app files + 1 test file, ≈ 1.2k lines
| File | Owns |
|---|---|
| `app.py` | FastAPI app, `/health`, Supabase-JWT auth (token-keyed cache until `exp`, B4), CORS from `FRONTEND_URL`, all routes. Starts listening *before* any slow work |
| `db.py` | Models for the frozen schema (incl. `bot_*`, read-only here), NullPool async session |
| `prices.py` | Angel session, instruments snapshot, quotes, market hours, `/api/market/*` logic |
| `trade.py` | Buy/sell fills, portfolio, orders journal, realized P&L |
| `coach.py` | **Cut** (default, see below) |
| `test_tradio.py` | The 42 contract goldens + price, fill, reconcile and market-hours tests (SQLite, fake Angel) |

## The one price path (`prices.py`)
`symbol → token` is a dict lookup in `instruments.json` (baked into the image, no network) → **one** batch
`getMarketData` call for all tickers → price. Only a symbol missing from the snapshot falls back to `searchScrip`.
- One overall deadline per request (18 s, as today); each Angel call inside it has its own shorter `wait_for`,
  including the session wait (B6). `get_price`/`ltpData` and the 3 s cache are deleted: one ticker is a batch of one.
- A background loop logs in to Angel **ahead of expiry** (B5) and on boot, lazily after the app is listening.
  Callers never log in; they use the current session or fail at once with a cause.
- A missing price is an error whose cause is one of `angel_down | not_in_snapshot | session_expired | no_quote`, never
  `"timed out"`. multi-price keeps AlgoBot's per-ticker error shape; the exact texts stay as the goldens lock them.
- Market hours: one set of NSE holiday dates plus one function. A test fails when today's year is not covered (B7).

## Fills and P&L (`trade.py`)
- Buy/sell price = live quote ± `PAPER_SLIPPAGE_BPS`. Market closed → rejected with the existing text.
- Fetch the price **before** opening the transaction (B3). Then one transaction: `SELECT … FOR UPDATE` on the user
  row and the holding (B1), check cash/shares, write holding + order + balance together.
- Realized P&L = (sell − average cost) × qty, stored on the order, as now.
- Portfolio: a holding with no price shows `current_price: null` and its `error`. Totals stay numbers (AlgoBot formats them with `:,.0f`, so `null` would crash it) and count that holding at cost, i.e. it adds no unrealized P&L (B2 narrowed, not removed).
- Invariant tested after random buy/sell sequences: `cash + Σ cost basis − Σ realized P&L = starting cash` (to within the half-paisa rounding of the stored average price).

## Routes kept / cut
Keep: `/health`, `/api/portfolio`, `/api/orders`, `/api/trade/buy|sell`, `/api/market/multi-price|status|history|search`,
`/api/watchlist` (3), `/api/user/profile`, `/username`, `/api/bot/*` (now behind login, B8: the `/bot` page sends the
same JWT).
Cut: `/api/market/price` (merged), `/categories`, `/api/portfolio/health`, `/portfolio/history`, `/api/user/goal`,
`/api/stream/*` (SSE: a second price source that can disagree with fills), `/api/coach/feedback`, `fundamentals`,
`log_redaction` (replaced by one logging filter on the `SmartApi`/`logzero` loggers), `migrate.py`, `seed.py`
(it calls `drop_all`), `api/index.py`, the Vercel backend config, `migrate-db.yml`, `FLY_MIGRATION.md`.

**Coach:** cut. AlgoBot does not call it; it needs a Groq key, a hand-written sector map and 600+ lines with
`fundamentals`. The owner can reverse this; the Coach task then slims it to ≤ 150 lines.

## Frontend: ≈ 3.2k lines (from 6.8k), pages that trade or show the bot
Keep: sign-in (sign-up merged in), auth callback + reset, `/dashboard` (watchlist + search + prices, polled
via multi-price), `/stock/[ticker]` (chart + order form), `/portfolio` (holdings, orders, P&L), `/bot` (read-only).
Delete: dead components (459 lines), landing hero, index strip (F1: requests tickers the backend cannot resolve),
onboarding, health score, categories, portfolio chart, `AnimatedNumber`, `ThemeProvider`, `ticker-names.ts`,
`price-stream.ts` (goes with SSE; F4), `proxy.ts`; drop `framer-motion`, `next-themes`. Fix F2 (stock-page day
change) by taking previous close from the price response; show errors instead of `catch {}` (F5).

## Infra
Dockerfile entrypoint `app:app`; `requirements.txt` pinned, pytest and `python-jose` out, `ijson` in a CI-only file.
`deploy-backend.yml` runs `pytest -q backend/test_tradio.py` first. The weekly snapshot commit drops `[skip ci]`
(or dispatches the deploy), so it reaches production. `fly.toml` stays always-on, swap kept until measured.

## HEALTH.md failure → fix
| Failure | Fix |
|---|---|
| Quote timeouts (snapshot never deployed) | Snapshot baked in and deployed weekly; token lookup is a dict |
| 3 s / unbounded session waits (B5, B6) | Background re-login ahead of expiry; every wait bounded |
| `None` price shown as cost (B2) | Error with a cause; totals `null` |
| Holiday table ends 25 Dec (B7) | One date set + a test that fails when the year runs out |
| Cold wake, boot health blip | Always-on (done); listen first, log in lazily |
| Overspend / double sell (B1, B3) | Price before the transaction; row locks |
| Blind to history | One log line per price request + error counters and uptime in `/health` |
| Memory on 256 MB | Cut categories + stream; target ≤ 120 MB RSS under load, re-measured in the dry run |
