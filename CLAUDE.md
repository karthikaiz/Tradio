# Tradio — rules for anyone (human or Claude) changing this codebase

Tradio is the owner's paper-trading platform for Indian (NSE) stocks: a FastAPI backend on Fly.io
(`tradio-backend`, one shared-cpu-1x 256 MB machine, always on) and a Next.js frontend. Users and data live in
Supabase (project `etnpvqalehpzdrrzugmn`, schema `tradio`). Its main user is **AlgoBot** (`~/Documents/Algobot`),
which trades through it 24/7. Goal: a platform that **fills at real prices, gets P&L right, never stalls**, and is
small enough to read in an afternoon.

## First principles, not refactoring
- Every route, service, table, page and setting must answer: *does a user or AlgoBot need this to paper-trade
  correctly?* If not, it goes. "The old code had it" is not a reason.
- Correctness first: a fill uses a real live price (plus the configured slippage), never a stale or made-up one;
  a missing price is an error, not a guess. Cash, holdings and realized P&L must always reconcile.
- Every claim is measured: latency, memory (256 MB VM), error rates from `fly logs`, before and after.

## Code: lean, justified, no slop (owner's rule)
- Fewest lines that do the job correctly (the restored frontend is exempt from re-slimming); every line earns its place and is easy to read. Simple over clever;
  a complex part stays only with a comment saying why.
- Targets (revise in SPEC only with a reason): backend ≈ 6 files + one `test_tradio.py`, ≤ ~2k lines of app code
  (from ~4.2k app + ~2.6k tests); frontend: the original UI, restored at the owner's request on 1 Jan 2027 (≈6.8k lines); keep its look, don't re-slim it.
- No speculative options, config flags for features that are off, wrappers of wrappers, or comments that repeat
  the code. Delete rather than switch off.
- Report `git diff --stat` and the total line count in each commit message body.

## Must stay exactly as it is
- **The API AlgoBot uses** — same paths, request and response fields, status codes and error texts:
  Supabase password login → JWT accepted by the backend, `GET /api/portfolio`, `GET /api/orders`,
  `GET /api/market/multi-price`, `POST /api/trade/buy`, `POST /api/trade/sell`, `GET /health`. Golden tests in
  `test_tradio.py` lock this before any rewrite. AlgoBot also writes `tradio.bot_status`, `tradio.bot_positions`,
  `tradio.bot_logs` directly and reads `tradio.users`; the `/bot` page reads them.
- **The database schema** (tables, columns, types) and Supabase auth. Any schema change is an owner decision:
  mark the task `- [!]`.
- Env var names (secrets live in Fly.io, Vercel and GitHub — never ask for them, never write a `.env`, never print
  them): ANGEL_API_KEY, ANGEL_CLIENT_ID, ANGEL_PASSWORD, ANGEL_TOTP_SECRET, DATABASE_URL, FRONTEND_URL,
  GROQ_API_KEY, SUPABASE_ANON_KEY, SUPABASE_PROJECT_REF, PAPER_SLIPPAGE_BPS, INSTRUMENTS_CACHE_PATH,
  MEMORY_LIMIT_MB; frontend NEXT_PUBLIC_API_URL, NEXT_PUBLIC_SUPABASE_URL, NEXT_PUBLIC_SUPABASE_ANON_KEY.
- The weekly instruments-snapshot workflow and `backend/app/data/instruments.json` keep working.

## Production data is off limits
- The Supabase project is production for Tradio **and** AlgoBot. Never write to it, migrate it, seed it or
  load-test it from here. Tests and dry runs use SQLite (`aiosqlite`) and a fake Angel feed; load tests (k6) run
  only against a local or staging instance.
- Read-only checks against production (GET a health endpoint, read `fly logs`) are fine.

## Deploying = pushing to `main` (GitHub Actions deploys `backend/**` to Fly.io)
- Build on branch `revamp`; push `revamp` freely as a backup (it does not deploy).
- Merge to `main` and push **only** when the task says so, all backend tests pass, the AlgoBot contract goldens
  pass, a local dry run (new backend + SQLite + AlgoBot's own `broker.Tradio` calls) passes, and it is **outside
  AlgoBot's working hours**: weekends, or weekdays 19:00–05:30 IST (its jobs run 06:00–18:30 on trading days).
- Never put "[skip ci]" anywhere in a commit message you mean to deploy (GitHub skips the workflow).
- After every push to `main`: `gh run watch` until the deploy finishes, then run AlgoBot's price + portfolio call
  against production (read only) and check `fly logs -a tradio-backend`. If anything broke, fix forward or
  `git revert` and push within the same session.
- Never force-push, never rewrite `main` history.

## Unattended runs (watchdog: ~/Documents/Finish_limit/watchdog.sh)
- One task from `TASKS.md` per session; `SPEC.md` says what "done" means. Commit after each task.
- No human answers questions mid-run: decide by these rules; if only the owner can decide, mark the task `- [!]`
  with the exact question and move on.

## Live feed (owner watches every session)
- First message, before any tool call: `PLAN:` + 3 plain-English bullets (what, why, how proven).
- Last message: `SUMMARY:` + 5 bullets — Did / Result (numbers) / Why it matters / Progress toward SPEC goal / Next.
- Every Bash call gets a short plain-English description. Say in one line when you hit a problem or change approach.

## Principles and verification
Before product, design or security decisions, read docs/PRODUCT.md, docs/DESIGN.md, docs/SECURITY.md. Prove every change with .claude/skills/verify/SKILL.md.
