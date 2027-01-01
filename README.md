# Tradio

Paper-trading platform for NSE stocks. FastAPI backend on Fly.io (`tradio-backend`), Next.js frontend on Vercel,
data and auth in Supabase (schema `tradio`). Its main user is AlgoBot, which trades through it 24/7.
Rules for changing it: `CLAUDE.md`. Why it looks like this: `SPEC.md`, `DESIGN.md`, `FEATURES.md`, `HEALTH.md`.

## Backend (`backend/`)
| File | Owns |
|---|---|
| `app.py` | FastAPI app, Supabase JWT auth, routes, CORS, `/health` |
| `db.py` | tables (unchanged schema) and the async session |
| `prices.py` | Angel session, instruments snapshot, batch quotes with bounded waits, market hours |
| `trade.py` | buy/sell fills, portfolio, orders, realized P&L |
| `ui.py` | routes only the web UI uses: market lists, live quotes, portfolio history and health, goal, AI coach |
| `test_tradio.py` | contract goldens (AlgoBot + frontend) and unit tests |
| `scripts/dry_run.py` | AlgoBot's own `broker.Tradio` against a local copy through a simulated day |
| `scripts/fetch_instruments.py` | bakes `app/data/instruments.json` (weekly workflow) |

Run the tests: `cd backend && python -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/pytest -q`
(SQLite and a fake Angel feed; never touches production).

Environment (secrets live in Fly.io, Vercel and GitHub): `DATABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_PROJECT_REF`,
`ANGEL_API_KEY`, `ANGEL_CLIENT_ID`, `ANGEL_PASSWORD`, `ANGEL_TOTP_SECRET`, `FRONTEND_URL`, `PAPER_SLIPPAGE_BPS`;
frontend `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`.

## Deploy
Push to `main`: GitHub Actions runs the tests, then `flyctl deploy` (`backend/**` only). Do it outside AlgoBot's hours
(weekdays 06:00–18:30 IST). `refresh-instruments.yml` re-bakes the symbol snapshot on Sundays and redeploys.
The frontend is the Vercel project `tradio` (https://tradio-seven.vercel.app): every push to `main` deploys it to
production; it proxies `/api/*` to `NEXT_PUBLIC_API_URL` (`next.config.ts` rewrite).

## Size: before → after
| | Before | After |
|---|---|---|
| Backend app code | 3,574 lines | 900 lines, 4 files |
| Backend tests | 2,863 lines, 17 files | 815 lines, 1 file |
| Frontend | 6,822 lines, 9 pages + 19 components | ≈600 lines, 7 routes (Dec 2026); original UI restored at the owner's request (Jan 2027): ≈6.8k lines |
