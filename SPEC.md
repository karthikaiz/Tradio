# Tradio — goal of this push: a small, correct, always-available paper-trading platform

## The owner's goal, in his words
"Clear-cut, minimal number of lines, effective code, where every word and every line has a meaning and a purpose."
Tradio must be a platform AlgoBot and the owner can **trust**: real prices, correct P&L, no stalls, and code
simple enough to understand quickly.

## Problem (from the repo's and production's own evidence, 19 Dec 2026)
- ~13.5k lines: backend ~4.2k app (9 routers, 7 services, models, auth, logging) + ~2.6k tests in 17 files;
  frontend ~6.8k (9 pages, 19 components). Docs: one stale `FLY_MIGRATION.md`.
- Price path spread over 4 modules (`market.py`, `price_stream.py`, `instruments.py`, `angel_client.py`), rewritten
  "more than once" (its own docstring). The instruments snapshot never reached production for two months (first
  committed 26 Oct, last deploy 21 Oct, weekly refreshes `[skip ci]`), so every symbol was looked up live and some
  timed out: AlgoBot saw "Symbol lookup unavailable: timed out" and `current_price: None` for 4 of 9 holdings.
- The machine auto-stopped when idle: 5.9 s per wake vs 0.6 s warm (fixed 19 Dec: always on, v22).
- History: Vercel paused the backend (402) when AlgoBot's polling used up the free quota; a boot restart loop
  from a 15 s health grace; 512 MB swap added for memory spikes on a 256 MB VM.
- The deploy workflow runs **no tests** before deploying.
- Where the frontend is deployed is unknown (`vercel.json` exists; `tradio.vercel.app` is someone else's app).
- `coach.py` (459 lines) carries a hand-written sector map; comments still mention yfinance, which is gone.

## How we get there (first principles)
1. **Inventory first**: every route, service, table, page, component and job — keep / merge / cut, one-line
   reason, who uses it (AlgoBot, the frontend, nobody).
2. **Lock the contracts**: golden tests for every request AlgoBot makes and every call the kept frontend makes,
   run against the old code first, then the new.
3. **Measure production**: latency, errors, memory, quote failures from `fly logs` and AlgoBot's logs — the
   rewrite must fix what is measured, not what is guessed.
4. **One clear price path**: snapshot → token → Angel quote, every wait bounded, a missing price is an error.
5. **Prove it**: local dry run with AlgoBot's own client, a k6 load test (AlgoBot's pattern + ~10 browser users)
   against a local/staging instance, memory under 256 MB.

## Files (target)
Backend: `app.py` (FastAPI app, auth, routes) · `db.py` (schema models, session) · `prices.py` (Angel session,
instruments, quotes, market hours, live stream) · `trade.py` (fills, portfolio, orders, P&L) · `coach.py` (LLM coach
+ fundamentals, only if kept) · `test_tradio.py`. Plus Dockerfile, fly.toml, workflows, `scripts/fetch_instruments.py`,
one `README.md`. Frontend: only the pages and components the inventory keeps.

## Done means
1. `FEATURES.md`: every old feature keep / merge / cut with reason and user.
2. `HEALTH.md`: what failed in production and why, with numbers (latency, errors, memory, quote failures).
3. Contract goldens (AlgoBot + frontend) green against the old code and the new.
4. Backend tests run in CI **before** deploy; local dry run with AlgoBot's client passes; k6 run recorded
   (p95 latency of multi-price/portfolio, error rate, peak memory) and no worse than before.
5. Deployed outside AlgoBot's hours; AlgoBot's next trading day has no Tradio errors.
6. Backend ≤ ~2k app lines in ≈ 6 files; frontend ≤ ~3.5k lines. Line count before/after in README.
