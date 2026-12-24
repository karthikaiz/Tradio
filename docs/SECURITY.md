# Security — Tradio threat model

Tradio moves **paper** money only. What makes it sensitive is what sits next to it: real Angel One brokerage
credentials, a production Supabase database shared with AlgoBot, and AlgoBot's decisions depending on Tradio's numbers.

## Assets (most valuable first)
1. **Angel One credentials** — `ANGEL_API_KEY`, `ANGEL_CLIENT_ID`, `ANGEL_PASSWORD`, `ANGEL_TOTP_SECRET`. They log in to a
   real brokerage account; Tradio uses them only for quotes, but whoever holds them could trade real money.
2. **Production database** (`DATABASE_URL`, Supabase project `etnpvqalehpzdrrzugmn`, schema `tradio`) — users,
   balances, holdings, orders, watchlists and AlgoBot's `bot_*` tables. Shared with AlgoBot, which writes to it directly.
3. **Ledger integrity** — balances, holdings, realized P&L and fill prices. AlgoBot sizes and judges its strategy by
   them, so a wrong number is a wrong decision even though the money is virtual.
4. **User accounts / sessions** — Supabase Auth logins and JWTs, especially AlgoBot's account.
5. **Availability** — AlgoBot trades through Tradio all trading day; a stall means missed or failed orders.
6. **Deploy credentials** — `FLY_API_TOKEN` (GitHub secret), Vercel project, GitHub repo write access.
7. Lower: `GROQ_API_KEY` (still listed in env, coach was cut), AlgoBot's strategy data in `bot_*` tables.

## Actors and trust boundaries
| Actor | Trust | Crosses into |
|---|---|---|
| Anonymous internet | none | `/health`, `/api/market/*` (no login), the sign-in page |
| Signed-in user (any Supabase account) | own data only | trade, portfolio, orders, watchlist, profile — scoped by `user_id`; **all** `/api/bot/*` |
| AlgoBot | a signed-in user + direct DB writer | the API above, plus writes `tradio.bot_*`, reads `tradio.users` with the DB URL |
| Owner / CI | full | Fly, Vercel, Supabase dashboards; push to `main` deploys the backend |
| Supabase Auth | trusted third party | verifies every new JWT (`GET /auth/v1/user`) |
| Angel One SmartAPI | trusted for prices, not for availability | quotes, candles, symbol search; every call is time-bounded |
| Angel scrip-master file | semi-trusted input | baked weekly into `instruments.json` by a GitHub Action after sanity checks |

Boundaries: browser → Next.js rewrite → FastAPI (Bearer JWT) → Postgres / Angel. The browser never talks to Angel or
the database; it talks to Supabase Auth directly with the public anon key.

## Threats we care about
| Threat | Mitigation in place | Gap / required |
|---|---|---|
| Angel credentials leak (logs, repo, error bodies) | Secrets only in Fly/GitHub env; `_DropSecrets` filter on SmartApi/logzero loggers (tested); `.gitignore` covers `.env` and logs | Never add an Angel order call; keep the filter when touching logging |
| Writes to production from dev/test/CI | Tests and dry run use SQLite + fakes; `CLAUDE.md` forbids prod writes, migrations, seeds, load tests | `seed.py` (which called `drop_all`) was deleted; don't reintroduce |
| One user reads/changes another's data | Every per-user query filters on the authenticated `user_id`; golden `test_orders_are_per_user` | — |
| Forged or expired JWT | Each new token is verified by Supabase; cache keyed by the exact token, evicted at `exp` | Revocation (sign-out, password reset) isn't seen until `exp` — accepted below |
| Ledger corruption by races (double spend, double sell) | Quote fetched before the transaction; `SELECT … FOR UPDATE` on user + holding; one commit for balance/holding/order; reconcile invariant tested | SQLite ignores `FOR UPDATE`, so locking is only exercised on Postgres — not tested locally |
| Fills at wrong/stale prices | No quote → 503, never a guess; market-hours gate; holiday table test fails when the year isn't covered | Holiday list must be extended every year |
| Bad input | Pydantic: ticker 1–20 chars, `quantity > 0` int, enum `trade_reason`, username regex, `limit ≤ 500` | — |
| Stall / resource exhaustion on a 256 MB VM | Bounded waits (18 s request, 7 s per Angel call, 20 s login); background re-login; always-on machine; Fly concurrency soft 20 / hard 30 | `/api/market/*` is unauthenticated: anyone can spend Angel quota and CPU. <!-- TODO confirm: acceptable, or put market routes behind login / rate limit? --> |
| Tampered instruments snapshot | Workflow asserts ≥1000 symbols and known tickers before committing | Workflow has `contents: write` and redeploys main; protected by GitHub repo access only |
| Bot data exposed to the internet | `/api/bot/*` now requires login (B8) | Any signed-in user can read AlgoBot's positions, thesis and logs. <!-- TODO confirm: restrict /bot to the owner's account? --> |

## Accepted risks / out of scope
- **It's paper money.** No payments, KYC, PII beyond email + username, or real orders — so no PCI/financial-grade
  controls, no 2FA requirement, no audit trail beyond the orders journal.
- **Open account creation**: any Supabase user is provisioned with ₹1,00,000 on first call. Fine while sign-up is
  closed or harmless. <!-- TODO confirm: is Supabase email sign-up enabled for this project? -->
- **Token revocation lag**: a revoked JWT keeps working against Tradio until its `exp` (Supabase default ~1 h).
- **CORS** allows `http://localhost:3000/3001`, `FRONTEND_URL` and any `https://*.vercel.app` origin with credentials.
  Accepted because auth is a Bearer header the attacker's page doesn't have, not a cookie.
  <!-- TODO confirm: narrow the *.vercel.app regex to the project's own preview domain? -->
- **500 bodies name the exception** (`{"detail": "TypeError: ..."}`) so AlgoBot's alerts show the cause. Accepted
  information disclosure; keep secrets out of exception messages.
- **Supabase anon key is public** in the frontend bundle by design; protection of the `tradio` tables against direct
  anon/authenticated access relies on Supabase RLS / grants. <!-- TODO confirm: RLS enabled (or no anon grants) on schema tradio? -->
- **AlgoBot writes the DB directly**, bypassing the API's checks for `bot_*` tables — trusted actor.
- **No rate limiting or WAF** beyond Fly's concurrency limits; DDoS is out of scope.
- Supply-chain risk of unpinned `requirements.txt` and `^` npm ranges is accepted for now. <!-- TODO confirm -->

## Secrets handling
- **Where they live:** backend secrets in Fly.io (`fly secrets`) and GitHub Actions secrets (`FLY_API_TOKEN`);
  frontend env in Vercel. Non-secret config is in `backend/fly.toml` `[env]` (`TZ`, `PAPER_SLIPPAGE_BPS`).
- **Names are fixed** (see `CLAUDE.md`): `ANGEL_*`, `DATABASE_URL`, `FRONTEND_URL`, `GROQ_API_KEY`, `SUPABASE_ANON_KEY`,
  `SUPABASE_PROJECT_REF`, `PAPER_SLIPPAGE_BPS`, `INSTRUMENTS_CACHE_PATH`, `MEMORY_LIMIT_MB`; frontend
  `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY` (public by design).
- **Rules:** never write a `.env`, never print or log a secret, never ask for one, never commit one. Local work uses
  fakes (`test_tradio.py`, `scripts/dry_run.py`, the verify skill's harness) and needs no secrets.
- **If one leaks:** rotate at the source (Angel One portal, Supabase dashboard, Fly token), update Fly/Vercel/GitHub,
  redeploy outside AlgoBot's hours. <!-- TODO confirm: who rotates, and is there a written procedure? -->
