# FEATURES — inventory of what Tradio has, and keep / merge / cut

## Baseline (19 Dec 2026, branch `revamp`, Python 3.12 venv at `backend/.venv`, nothing fixed yet)

**Tests:** `pytest` over 17 files in `backend/tests/`: **164 passed, 8 failed** (172 total, 8.4 s).

| Failing test | Cause | Real bug? |
|---|---|---|
| `test_health::test_health_reports_memory` | `/health` reads `/proc/self/status`, which macOS lacks, so `rss_mb` is `None` | No. Linux-only; passes on Fly |
| `test_instruments` × 7 (bake, snapshot round trip, bad download ×4, missing download) | `scripts/fetch_instruments.py` imports `ijson`, which is not in `requirements.txt` (only the weekly workflow installs it) | Test-environment gap: the tests need `ijson` but CI would not install it |

**Line counts** (comments and blanks included):

| Part | Files | Lines | Target |
|---|---|---|---|
| Backend app (`backend/app/**/*.py`) | — | 3,574 | ≤ ~2,000 |
| Backend other (`migrate.py`, `seed.py`, `scripts/`) | — | 233 | — |
| Backend tests (`backend/tests/*.py`) | 17 | 2,863 | one `test_tradio.py` |
| Frontend (`ts/tsx/css/js/mjs`, no `node_modules`/`.next`) | — | 6,822 | ≤ ~3,500 |

Not counted: `backend/api/index.py` (Vercel entry, to review in Read 1/2).

---

# Backend inventory (Read 1/2, 19 Dec 2026)

"Frontend caller" is from `grep` of `frontend/lib/api.ts`; which page uses each is filled in by Read 2/2.
AlgoBot's calls are from `Algobot/broker.py` and `portfolio.py`: `/health`, `/api/portfolio`, `/api/orders`,
`/api/market/multi-price`, `/api/trade/buy|sell`. Nothing else.

## Routes

| Method path | Caller | Verdict | Reason |
|---|---|---|---|
| GET `/health` | AlgoBot, Fly check | **keep, simplify** | Liveness is needed. `recent_price_timings` and the `/proc` memory block are debugging aids; keep one cheap RSS reading (Linux only), drop the timings deque |
| POST `/api/trade/buy`, `/sell` | AlgoBot, frontend | **keep** | Core. Error texts and codes are the contract |
| GET `/api/portfolio` | AlgoBot, frontend | **keep** | Core. See bug B2 (missing price counted at cost) |
| GET `/api/orders` | AlgoBot, frontend | **keep** | Core |
| GET `/api/market/multi-price` | AlgoBot, frontend | **keep** | Core; the one batch price path |
| GET `/api/market/price` | frontend | **merge** into multi-price | One ticker is a batch of one; delete the second price path (`get_price`, `ltpData`) |
| GET `/api/market/status` | frontend | **keep** | Tiny; the trade gate uses the same function |
| GET `/api/market/history` | frontend | **keep if a page charts it** (Read 2/2) | Angel candles; unbounded wait (bug B6) |
| GET `/api/market/search` | frontend | **keep if a page uses it** (Read 2/2) | Unbounded session wait (B6) |
| GET `/api/market/categories` | frontend | **keep if a page uses it** (Read 2/2) | Hard-coded 30-name list; unbounded (B6) |
| GET `/api/portfolio/history` | frontend | **cut or slim** | 100 lines, one Angel candle call per ticker in a loop, replays orders; hard-codes the 100,000 start; last point uses a historical close, not a live price |
| GET `/api/portfolio/health` | frontend | **cut (decide in Read 2/2)** | 110 lines of invented scoring (diversification/concentration/activity/discipline) that no trade depends on; only the dashboard shows it |
| GET `/api/watchlist`, POST, DELETE `/{ticker}` | frontend | **keep** (small) | Table `watchlist` is in the schema; 69 lines. Unused `DEFAULT_TICKERS` goes |
| GET `/api/user/profile`, PATCH `/username`, `/goal` | frontend | **keep username; goal only if the coach stays** | `goal` only feeds the coach prompt |
| POST `/api/coach/feedback` | frontend | **decide in Coach task** | 459 lines; a hard-coded sector map, a 40-line prompt, three caches; calls Groq and Supabase. AlgoBot never uses it. Likely cut or slim to ≤150 lines |
| GET `/api/stream/prices` (SSE), `/api/stream/health` | frontend (`lib/price-stream.ts`) | **cut unless Read 2/2 shows a page needs ticks** | `price_stream.py` (187) + `stream.py` (72) + `loop_lock.py` (33) exist only for it. Fills never use it; a second price source that can disagree with the quote path |
| GET `/api/bot/status`, `/positions`, `/scan-results`, `/logs` | frontend `/bot` page | **keep (read-only)** | Owner's rule: the `/bot` page reads these tables. No auth: any visitor can read bot positions and logs (see B8) |

## Services, modules and jobs

| Item | Lines | Verdict | Reason |
|---|---|---|---|
| `services/market.py` | 467 | **rewrite → `prices.py`** | Two quote paths (`get_price` ltpData, `get_prices_batch` getMarketData), deadline machinery, timings deque, 40 lines of comment history. One batch path with one deadline is enough |
| `services/instruments.py` | 259 | **keep the idea, shrink** | Snapshot → token → `searchScrip` fallback is right. Drop disk cache and names map unless search needs names |
| `services/angel_client.py` | 75 | **keep, fix** | Login only on demand (B5) |
| `services/market_hours.py` | 130 | **keep, shrink** | Holiday table ends 25 Dec 2026 (B7). A date set plus one function is enough |
| `services/trade.py` | 188 | **keep → `trade.py`** | Fills, slippage, reconcile. Bugs B1, B3 |
| `services/price_stream.py`, `routers/stream.py`, `loop_lock.py` | 292 | **cut** (see stream row) | `LoopLock` exists only because module singletons hold asyncio locks across test loops |
| `services/fundamentals.py` | 157 | **cut with the coach** | Reads another table (`screener_snapshots`) via the anon key; enrichment only |
| `auth.py` | 70 | **keep, fix** | B4 |
| `database.py` | 52 | **keep → `db.py`** | NullPool is right for pgbouncer |
| `models.py` | 184 | **keep → `db.py`** | Schema is frozen. `BotScanResult` is read by `/bot` |
| `log_redaction.py` | 95 | **cut or shrink to ~15 lines** | Guards against smartapi logging the login payload. Real risk, but a logging filter for `SmartApi` and `logzero` loggers does it in a few lines instead of patching the record factory for the whole process |
| `schemas.py` | 1 | **cut** | Empty |
| `api/index.py`, `vercel.json` | 6 | **cut** | Vercel backend entry. The backend runs on Fly (SPEC: Vercel paused it with a 402) |
| `migrate.py` (78), `seed.py` (53) | 131 | **cut** | The schema exists in production and is frozen. `seed.py` calls `drop_all`: one wrong `DATABASE_URL` and it wipes production. `migrate.py` creates tables and an empty default watchlist loop. Neither may be run from here (CLAUDE.md) |
| `scripts/fetch_instruments.py` | 102 | **keep** | The weekly snapshot workflow needs it. Add `ijson` to a CI-only requirement so its tests run |
| Startup Angel warm-up task | 12 | **keep, replace with a refresh loop** | See B5 |
| Background tasks / jobs | — | none besides the warm-up | |

## Tables (schema frozen)

| Table | Written by | Read by | Verdict |
|---|---|---|---|
| `users` | auth auto-provision, trade, user router; AlgoBot reads | all | keep |
| `portfolio`, `orders` | trade | portfolio, orders, history, health, AlgoBot | keep |
| `watchlist` | watchlist router | watchlist | keep |
| `bot_status`, `bot_positions`, `bot_logs`, `bot_scan_results` | AlgoBot directly | `/api/bot/*` | keep (models only) |
| `screener_snapshots` (not in `models.py`) | AlgoBot | `fundamentals.py` | not ours; goes with the coach |

## Bugs and unbounded waits found

| # | Where | Problem | Effect |
|---|---|---|---|
| B1 | `trade.py` buy and sell | Read-modify-write on `users.virtual_balance` and `portfolio` with no row lock (`SELECT … FOR UPDATE`) | Two concurrent orders for one user (AlgoBot plus the frontend, or a retry after a timeout) can both read the same balance and overspend, or both sell the same shares. Cash and holdings stop reconciling |
| B2 | `portfolio.py:73` | A holding with no price is valued **at cost** in `total_current_value` and the totals | Breaks "a missing price is an error, not a guess": total P&L looks fine while 4 of 9 holdings had `current_price: None`. Totals must be `None`/flagged when any price is missing |
| B3 | `trade.py` sell | `get_price()` runs **inside** `async with db.begin()`, so a DB connection and transaction stay open during a network call that can wait on a login | A slow Angel call pins a Supabase connection per sell. Buy fetches the price first (right); sell does not |
| B4 | `auth.py` | Every request makes a Supabase HTTP call (5 s timeout) and a DB read, nothing cached | Adds a network round trip to every AlgoBot call, including each `/health`-adjacent poll, and Supabase auth being slow stalls the whole API. A short JWT-keyed cache (`exp` from the token) removes it. Also: the JWT is never verified locally |
| B5 | `angel_client.py`, `market.py` | Session expires after a flat 6 h; the next price call finds it expired, tries to log in, waits only 3 s (`_SESSION_WAIT_S`), fails, and the 15 s failure cooldown then fails every poll for 15 s. Nothing logs in ahead of expiry | Predictable "session not ready" errors about every 6 h and after each restart. A scheduled re-login before expiry fixes it |
| B6 | `routers/market.py` history/search/categories, `stream.py`, `get_price` | `angel_session.client()` awaited with no timeout; `run_in_executor` with no `wait_for` in history/search/categories | A login in progress (up to 20 s) holds these requests with no bound; `get_price` (used by **buy/sell**) also has no session bound, only the 8 s quote one |
| B7 | `market_hours.py` | Holiday list ends 25 Dec 2026; today is 19 Dec | From 1 Jan 2027 NSE holidays count as open: buys and sells would fill on stale last-close prices |
| B8 | `routers/bot.py` | No auth on `/api/bot/*` | Anyone can read the bot's positions, theses and logs |
| B9 | `main.py` | `/health` imports `recent_price_timings` inside a try; `on_event` is deprecated; CORS allows a hard-coded LAN IP and Tailscale IP | Cosmetic; delete |
| B10 | `trade.py` | `except MarketDataError as e: raise e` twice (no-ops); sell of a held ticker fetches the price even if the market gate already passed | Dead code |
| B11 | `requirements.txt` | No version pins; `ijson` missing; pytest packages in the production image; `python-jose` unused (auth calls Supabase, not jose) | Non-reproducible builds, bigger image and memory |
| B12 | `fly.toml` | `swap_size_mb = 512` and a comment about yfinance (gone) | Swap hides memory growth; re-measure in HEALTH.md before removing |
| B13 | `portfolio.py` `/portfolio/history` | `STARTING_BALANCE` hard-coded to 100,000 | Wrong for any user whose start balance differs |

## Reading the price path against the spec

- Fill price today: `get_price` → 3 s cache → `ltpData`, one symbol at a time. The portfolio and multi-price use `getMarketData` batches. Two paths, two caches' worth of behaviour: delete the first.
- Every wait on the AlgoBot path is bounded except B6's session wait inside `get_price`. The deadline plumbing (`_deadline`, 3 timeouts, `BATCH_DEADLINE_S`) is correct but takes ~120 lines to say "18 s total".

## Line budget implied by these verdicts

Keep and shrink: trade (188→~110), prices (467+259+75+130→~250), db (236→~170), app/auth/routes/bot/watchlist/user/orders/portfolio (~700→~450). Cut: stream (292), fundamentals (157), coach (459 unless slimmed to ≤150), log_redaction (95→~15), migrate/seed/schemas/api (~140). That lands at ≈ 1,100–1,300 app lines, inside the 2k target.

---

# Frontend, workflows and infra inventory (Read 2/2, 19 Dec 2026)

Frontend = 6,822 lines, 10 routes, 19 components, 5 `lib/` files. Calls are from `grep` of `api.*`, `usePriceStream`, `fetch`.

## Pages (route → backend calls → verdict)

| Route | Lines | Backend calls | Verdict | Reason |
|---|---|---|---|---|
| `/` landing | 335 | multi-price (3 index tickers, 60 s) | **cut to a sign-in page** | Marketing hero + index tiles; redirects signed-in users to `/dashboard`. Nothing here is needed to paper-trade |
| `/sign-in`, `/sign-up` | 298 + 289 | Supabase auth only | **merge** into one auth page | Two near-identical forms. Sign-up is only needed if the owner wants other users |
| `/forgot-password`, `/auth/reset-password`, `/auth/callback` | 96 + 113 + 61 | Supabase auth only | **keep callback + reset, cut forgot** if the owner has no other users; else keep all | Password recovery for one owner is a Supabase dashboard action |
| `/dashboard` | 165 | multi-price (indices), StockList (multi-price + SSE), categories, health score, onboarding | **keep, slim** | Watchlist + search + prices are the trading entry point. Index strip, categories, health score, onboarding cut (below) |
| `/stock/[ticker]` | 250 | price (3 s poll), history (ChartPanel), buy/sell/coach/market-status (OrderForm) | **keep** | The trade screen: chart + order form |
| `/portfolio` | 29 | portfolio (context), orders, portfolio/history | **keep** | Holdings, orders and P&L are the point. History chart is a nice-to-have: cut unless backend keeps it |
| `/bot` | 382 | bot/status, positions, scan-results, logs | **keep (read-only)** | Owner's rule: the page reads `tradio.bot_*` |

## Components

| Component | Lines | Used by | Verdict | Reason |
|---|---|---|---|---|
| `OrderForm` | 582 | stock page | **keep, shrink** | Buy/sell form. Carries coach call, trade-reason picker, market-status check; most of the size is styling |
| `Navbar` | 509 | landing, TerminalShell | **cut to ≈ 60 lines** | Search, index strip, profile/username editor, theme toggle; only sign-out + links are needed |
| `ChartPanel` | 388 | stock page | **keep** | Candles from `/api/market/history` (`lightweight-charts`) |
| `PortfolioPanel` | 328 | portfolio page | **keep, shrink** | Holdings + orders table |
| `OnboardingModal` | 298 | dashboard | **cut** | Goal picker for new learners; the owner and AlgoBot do not need it (backend `PATCH /api/user/goal` goes with it) |
| `MarketWatch` | 227 | **nobody** | **delete (dead)** | Never imported |
| `HealthScoreWidget` | 204 | dashboard | **cut** | "Discipline score" gimmick; needs `/api/portfolio/health` |
| `MarketCategories` | 177 | landing, dashboard | **cut** | Gainers/losers/active/stable; backend `/api/market/categories` is the heaviest route (memory spikes, why swap exists) |
| `SearchBox` | 175 | dashboard | **keep, merge with Navbar search** | Two search boxes; one is enough |
| `StockList` + `StockRow` | 146 + 111 | dashboard | **keep, merge** | The watchlist table; one component |
| `PortfolioChart` | 139 | PortfolioPanel | **cut** | Equity curve from `/api/portfolio/history` |
| `ui/TickerTape` 112, `ui/GlassCard` 82, `ui/PageTransition` 24, `ui/LiveDot` 14 | 232 | **nobody** | **delete (dead)** | Never imported |
| `ui/AnimatedNumber` | 56 | dashboard, stock page | **cut** | Cosmetic count-up; also the main reason for `framer-motion` |
| `BottomTabBar` 91, `TerminalSidebar` 81, `StatusBar` 66, `TerminalShell` 25 | 263 | shell | **merge** into one layout | Four files for one nav frame |
| `ThemeProvider` | 16 | layout | **cut** | One theme is enough (drops `next-themes`) |

## `lib/` and config

| File | Lines | Verdict | Reason |
|---|---|---|---|
| `api.ts` | 362 | **keep, shrink to ≈ 120** | 150 of the lines are TypeScript types, ~half for cut features (coach, health, goal, categories, watchlist if cut) |
| `trading-context.tsx` | 124 | **keep, slim** | Portfolio + watchlist state. Watchlist has two stores (server and localStorage): keep the server one only |
| `auth-context.tsx` | 71 | **keep** | Supabase session + token |
| `price-stream.ts` | 60 | **decide with backend** | SSE ticks from `/api/stream/prices`. The backend stream and this hook go together: keep both or cut both (design task) |
| `ticker-names.ts` | 107 | **cut** | Hand-typed ticker→name map for ~100 stocks; the backend search already returns names |
| `supabase.ts` 6, `proxy.ts` 5, `next.config.ts` 17 | 28 | keep (`proxy.ts` is a no-op: **delete**) | `proxy.ts` only returns `NextResponse.next()` |
| `next.config.ts` | 17 | **keep, fix** | Hard-codes two private dev IPs in `allowedDevOrigins`; rewrite `/api/*` to `NEXT_PUBLIC_API_URL` is the real wiring |
| `package.json` deps | — | **drop** `framer-motion`, `next-themes` | Only cosmetic animation and theming |
| `frontend/README.md`, `AGENTS.md`, `CLAUDE.md`, 5 `public/*.svg` (empty files) | — | **delete** | Create-next-app leftovers |

## Frontend bugs found

- **F1** Index tiles (`NIFTY 50`, `SENSEX`, `BANK NIFTY` on `/` and `/dashboard`) request `^NSEI`, `^BSESN`, `^NSEBANK`. Nothing in the backend resolves those (a yfinance leftover), so each errors and the `catch { /* silently ignore */ }` hides it: the tiles are silently empty. Their "change" is also measured against the first price fetched in the session, not the previous close.
- **F2** Stock page (`app/stock/[ticker]/page.tsx:38`): `setPrevPrice((p) => (p !== null ? price : null))` starts at `null` and can only stay `null`, so the day change and change % never show.
- **F3** `allowedDevOrigins` in `next.config.ts` hard-codes private IPs.
- **F4** `lib/price-stream.ts` connects straight to `NEXT_PUBLIC_API_URL` (default `http://localhost:8000`), unlike every other call (relative `/api/*`), so it breaks if that variable is unset in the frontend build.
- **F5** Many calls are `catch {}` with no message (watchlist, portfolio refresh, index strip): failures are invisible to the user.

## Workflows and infra

| Item | Lines | Verdict | Reason |
|---|---|---|---|
| `.github/workflows/deploy-backend.yml` | 32 | **keep, add tests** | Deploys on push to `main` touching `backend/**`; **no tests run first** (CI task). `--ha=false` correct |
| `.github/workflows/refresh-instruments.yml` | 70 | **keep (required)** | Weekly snapshot. Its commit is `[skip ci]` so it never deploys: the snapshot only reaches production on the next backend change (root of the 2-month staleness). Fix: let it trigger the deploy, e.g. `workflow_dispatch` of deploy after commit. Also installs `ijson`, which `requirements.txt` lacks (baseline failures) |
| `.github/workflows/migrate-db.yml` | 37 | **cut** | Manual seed + migrate of a *fresh* Postgres; schema is frozen and production exists. Also the only caller of `seed.py`/`migrate.py` |
| `backend/Dockerfile` | 20 | **keep, edit later** | Single uvicorn worker, correct. Entrypoint `app.main:app` changes to `app:app` after the rewrite |
| `backend/fly.toml` | 56 | **keep, trim** | Always-on is right. Comments are stale (yfinance, "auto-stop", swap rationale); `swap_size_mb = 512` is a workaround for the categories route: revisit after it is cut. Concurrency soft 20 / hard 30 is fine for AlgoBot + a few browsers |
| `backend/vercel.json`, `backend/api/index.py` | 5 + 6 | **delete** | Vercel serverless entry for a backend that moved to Fly |
| `backend/FLY_MIGRATION.md` | 63 | **delete** | Migration is done; says auto-stop and "frontend stays on Vercel" (both out of date). Facts worth keeping go in `README.md` |
| root `vercel.json` | 9 | **keep, unverified** | `experimentalServices` pointing at `frontend/`; hosting still unknown (next task) |

## Dead weight tally

Pages/components never imported: `MarketWatch`, `TickerTape`, `GlassCard`, `PageTransition`, `LiveDot` = **459 lines**. Cut as cosmetic or off-purpose (landing hero, Navbar extras, Onboarding, HealthScore, Categories, PortfolioChart, AnimatedNumber, ThemeProvider, ticker-names, forgot-password, proxy, sign-up merge) ≈ **2,600 lines**. Conservative result: ≈ 3.2k lines, under the 3.5k target without touching the kept pages' logic.

## Backend routes the kept frontend calls (input for the contract goldens)

`GET /api/market/multi-price`, `/api/market/history`, `/api/market/search`, `/api/market/status` (OrderForm), `GET /api/portfolio`, `/api/orders`, `POST /api/trade/buy|sell`, `GET /api/bot/status|positions|scan-results|logs`, plus (undecided) `/api/watchlist` GET/POST/DELETE, `/api/stream/prices`, `/api/portfolio/history`, `/api/coach/feedback`, `/api/user/profile|username`. Cut with their pages: `/api/market/categories`, `/api/portfolio/health`, `/api/user/goal`, `/api/market/price` (merged into multi-price).

## Frontend hosting (found 19 Dec 2026)
- The Next.js app is deployed on **Vercel**, team `karthik-c-rs-projects`, project `tradio`: GitHub deployments by `vercel[bot]` (18 Production, 4 Preview). Latest Production deploy 19 Dec 2026 17:27 UTC, state `success`: `tradio-1cu46lj4o-karthik-c-rs-projects.vercel.app`. The stable alias is not visible from here (Vercel CLI token invalid).
- Deploys happen on every push, so the frontend revamp ships when `main` is pushed; Vercel check failures on commits are expected per memory note (free limit).
- `fly ssh ... printenv FRONTEND_URL` exited 1 (not needed: hosting is established).
