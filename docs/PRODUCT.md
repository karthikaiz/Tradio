# Product — Tradio

## Who it's for, and the job
- **AlgoBot** (`~/Documents/Algobot`), the main user: an automated strategy that paper-trades NSE equities through
  Tradio's API 24/7 (jobs 06:00–18:30 IST on trading days). Job: *fill my orders at real market prices and keep an
  exact ledger, so my paper P&L means something before real money is involved.*
- **The owner**, through the web app: watch what AlgoBot holds and does (`/bot`, `/portfolio`) and place the odd
  manual paper trade. Job: *trust the numbers at a glance.*
- Anyone else with a Supabase login gets an account with ₹1,00,000 on first sign-in. Whether other people are meant
  to use Tradio at all is unclear. <!-- TODO confirm: is Tradio single-owner (+ AlgoBot) or open to other users? Is Supabase sign-up open? -->

## Core flows (ranked)
1. **AlgoBot trades**: password login → JWT → `GET /api/market/multi-price` → `POST /api/trade/buy|sell` →
   `GET /api/portfolio` / `GET /api/orders`. This API is a frozen contract (see `CLAUDE.md`).
2. **Owner checks the bot**: `/bot` (status, open positions, today's scan, logs) and `/portfolio` (cash, holdings,
   unrealized/realized P&L, order history).
3. **Owner trades by hand**: search → `/stock/[ticker]` (chart + order form) → Buy/Sell.
4. **Watchlist** on `/dashboard`: tickers with live prices, polled every 5 s.

## Product principles
1. **Real prices or no fill.** A fill is a live Angel quote ± `PAPER_SLIPPAGE_BPS`. A missing price is an error with
   a cause, never a stale or guessed number.
2. **The ledger always reconciles.** `cash + Σ cost basis − Σ realized P&L = starting cash`. Money is Decimal, to the paisa.
3. **Never stall.** Every upstream wait is bounded (18 s per price request; AlgoBot gives up at 20 s); liveness never
   waits on Angel.
4. **The AlgoBot contract does not move.** Paths, fields, status codes and error texts stay byte-for-byte; golden
   tests guard them. A change AlgoBot would notice is a coordinated change to both repos.
5. **Small enough to read in an afternoon.** Every route, page and line must be needed to paper-trade correctly;
   delete rather than switch off. (Targets: backend ≤ ~2k app lines, frontend ≤ ~3.5k.)
6. **Errors are visible.** Show the backend's error text (per ticker, per order); no silent `catch {}`, no ₹0 for "unknown".
7. **Behave like a real market.** NSE hours and holidays gate trading; slippage makes paper fills slightly worse,
   so paper results don't flatter live ones.

## Non-goals
- Real-money trading or routing orders to a broker. Angel One is used only for quotes.
- Derivatives, intraday margin/leverage, short selling, limit/stop orders. <!-- TODO confirm: market orders only, long-only, is that final? -->
- An AI coach, portfolio "health scores", categories, live SSE streams, onboarding, landing pages (all cut in the
  2026 revamp; `FEATURES.md` has the reasons).
- Multi-exchange support (NSE equities only), mobile apps, social features.
- Changing the database schema or Supabase auth without an explicit owner decision.
