# Design principles — Tradio

Concise rules only. The detailed target architecture, route keep/cut list and failure → fix table live in
[`../DESIGN.md`](../DESIGN.md); history in [`../FEATURES.md`](../FEATURES.md) and [`../HEALTH.md`](../HEALTH.md).

## Visual language
- **Dark trading-terminal look.** Tokens in `frontend/app/globals.css`: `--bg #16161E`, `--surface #1E1E28`,
  `--border #2A2A3A`, `--accent #00E5FF` (brand/primary), `--up #00C087` (gain, Buy), `--down #FF4D4D` (loss, Sell,
  errors), `--text #E8EDF7`, `--muted #8890A8`. Use the variables, not new hex values.
- **Type:** Geist Sans for UI, Geist Mono for the wordmark and dense status rows; `tabular-nums` everywhere so
  figures line up.
- **This is the original Tradio UI, restored on 1 Jan 2027 at the owner's request** after the Dec 2026 slim rewrite:
  terminal-style labels (`PORTFOLIO_OVERVIEW`, `_EXECUTE_BUY`), left sidebar + top bar + bottom status bar, ticker tape,
  Market Overview tabs (gainers/losers/active/stable), Portfolio Health, portfolio value chart, candle/area stock chart,
  "why this trade" reasons and the AI coach, onboarding tour. Keep this look; don't re-slim it.
- **Components:** `components/` (Navbar, TerminalSidebar, StatusBar, MarketWatch, PortfolioPanel, OrderForm, …) and
  `components/ui/` (GlassCard, AnimatedNumber, TickerTape, …), Tailwind v4, framer-motion for transitions.
  Dark-only is permanent (Owner, 24 Dec 2026).
- **Money:** en-IN grouping with ₹ (`toLocaleString("en-IN")`); `—` for unknown, never `₹0`.
- Spacing is Tailwind's default scale; 4 px radius; content max width `max-w-5xl`.

## Interaction principles
- **Feedback on every action:** order result line ("Bought 3 @ ₹2,500.00") or the backend's error text in `--down`.
  The UI shows an *estimate*; the server's fill price is the truth.
- **Errors, not silence:** show API errors inline (per ticker in tables, a banner per page). Keep the last good data
  when a poll fails (`useApi`).
- **Empty states say what to do next** ("Your watchlist is empty. Search for a stock and use ★ on its page.").
- **Loading:** pages render nothing until data or the session is known; no skeletons or spinners. Kept as is: single user, fast API.
- **Auth:** Supabase email/password (`/sign-in`, `/sign-up`, `/forgot-password`); signed-out users are sent to sign-in.
- **Accessibility bar:** semantic tables, native inputs/buttons, visible focus border on inputs; losses also carry a minus
  sign, gains don't (colour is the main signal). Target: readable for the owner (good contrast, resizable text, keyboard use where easy); no formal WCAG work (Owner, 24 Dec 2026).
- Polling, not streaming: live prices every 5 s (`usePriceStream` → `/api/market/quotes`), market lists every 60 s, `/bot` every 30 s.

## Engineering design
- **Shape:** Next.js 16 (App Router; every page is a client component) on Vercel (Vercel team `karthik-c-rs-projects`, project `tradio`, deployed from GitHub; see FEATURES.md) → relative `/api/*` rewritten to the FastAPI
  backend on Fly.io (`NEXT_PUBLIC_API_URL`) → Supabase Postgres (schema `tradio`) and Angel One SmartAPI for quotes.
  Supabase Auth issues the JWT; the backend checks it with Supabase once per token.
- **Backend boundaries:** `app.py` (routes, auth, CORS, health) · `db.py` (frozen schema models, session) ·
  `prices.py` (Angel session, instruments snapshot, batch quotes, market hours) · `trade.py` (fills, portfolio,
  orders, P&L) · `ui.py` (UI-only routes, never called by AlgoBot) · `test_tradio.py` (contract goldens + unit tests). Routes stay thin; logic goes in `prices`/`trade`.
- **One price path:** snapshot dict lookup → one batch `getMarketData` → price, with one deadline. No second quote
  path, no cache that can disagree with fills.
- **Correctness mechanics:** quote before opening the transaction; then lock user + holding rows (`FOR UPDATE`) and
  write balance, holding and order together.
- **Frontend boundaries:** `lib/api.ts` (types + `api.*` calls), `lib/auth-context.tsx` (Supabase session),
  `lib/trading-context.tsx` (portfolio, watchlist, selected stock), `lib/price-stream.ts` (polled live prices),
  pages under `app/`, components under `components/`. Routes only the UI needs live in `backend/ui.py`.
- **Conventions:** fewest lines that do the job; a comment only says *why*; report `git diff --stat` and line count
  in commit bodies; tests use SQLite + fakes, never production.
- **Do not introduce:** new services or infra, ORMs/state libraries/UI kits, feature flags for off features,
  wrappers of wrappers, a second price source, schema changes, or new env var names without an owner decision.
