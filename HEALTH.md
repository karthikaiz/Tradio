# HEALTH — what fails in production, how often, why

Measured 19 Dec 2026 ~18:00 UTC, read only (`fly logs`, `fly status`, `fly machine status`, `fly ssh console` reading
`/proc`, `curl /health`). Nothing was written to production.

## Evidence limits (read first)
Fly keeps only the last **100 log lines per app** (~33 min of Tradio, ~1 day of AlgoBot because it is quiet on a
non-trading day). AlgoBot's own POSTMORTEM.md says "the logs are gone (Fly logs are ephemeral)". So error *rates*
over weeks cannot be reconstructed from logs; the numbers below are either a live measurement or a single
observation, and are labelled as such. The rewrite should make this measurable from now on (see "Gaps").

## Numbers (live, v22, started 17:29 UTC, 33 min of uptime at measurement)
| What | Value | Source |
|---|---|---|
| Machine | shared-cpu-1x, 256 MB (kernel sees 214,860 kB), +512 MB swap, 1 machine, always on | `fly machine status` |
| Resident memory (app process) | 86.1 MB at boot check, 93.5 MB after a price + portfolio call (36.5% of 256) | `/health` |
| MemAvailable (whole VM) | 88 MB of 215 MB | `/proc/meminfo` |
| Swap used / swap-ins / swap-outs | 0 MB / 0 / 0 pages since boot | `/proc/meminfo`, `/proc/vmstat` |
| OOM kills since boot | 0 | `/proc/vmstat` |
| `GET /health`, warm, from the owner's laptop, n=10 | 0.58–1.10 s, median 0.67 s, 10/10 HTTP 200 | `curl -w %{time_total}` (includes TLS and the network path to Amsterdam, so it is not server time) |
| Price path, server side (AlgoBot-style multi-price, 9 and 5 tickers) | 0.64 s and 0.56 s total, tokens 0.0 s (snapshot hit), 9/9 and 5/5 priced, 0 failed | `/health` `recent_price_timings` |
| Fly health check | 30 s interval, 100% 200 OK in the buffer; one **failure at 17:29:39** (1 s after boot) before it passed at 17:29:41 | `fly logs` |
| Cold start (deploy v22) | machine up in 5.97 s; app ready 3 s later; Angel session "in pool" at 17:29:41 | `fly logs` |
| 5xx / tracebacks in the 33-min buffer | 0 | `fly logs` |
| Releases | v22 (19 Dec) after v21 (21 Oct): **two months with no deploy**; v12–v20 landed between 28 Aug and 15 Sep (9 releases in 3 weeks) | `fly releases` |
| AlgoBot local logs (11–12 Dec, 2,252 lines) | 0 Tradio errors | `~/Documents/Algobot/logs` |

## What failed in production, and why
1. **Quote failures: `Symbol lookup unavailable: timed out`** (evidence: AlgoBot warning at 16:13:56 UTC today,
   `FEDERALBNK`, ~24 s after its login; the SPEC records 4 of 9 holdings with `current_price: None` earlier today).
   *Cause*: the deployed image (v21, 21 Oct) had no instruments snapshot. The weekly snapshot refresh was committed
   with `[skip ci]`, so it never deployed. Each symbol fell back to a live search through Angel, which waits on the
   shared Angel session (B5/B6: a login holds every caller, waits are unbounded or 3 s). *State now*: v22 has the
   snapshot; the two timings above show `tokens_s: 0.0`. The cure is structural: a snapshot that deploys, and
   bounded waits.
2. **Cold wake 5.9 s vs 0.6 s warm** (SPEC, measured before today). *Cause*: `auto_stop_machines`. Fixed 19 Dec
   (always on, v22). Verified: warm health 0.6–1.1 s, no wake events in the buffer.
3. **Boot health-check blip**: the check fails once for ~2 s on each deploy (17:29:39, app not listening until
   17:29:41). Harmless with one machine and a grace period, but it is why an earlier 15 s grace caused a restart
   loop (SPEC). The new app must listen before it does slow work (lazy Angel login), and the grace stays generous.
4. **Memory spikes on 256 MB** (history: 512 MB swap added). Today: 86–94 MB RSS, no swap use, no OOM. Not a
   current failure; the swap is insurance. The rewrite must not regress this (target ≤ 120 MB RSS under load).
5. **Backend paused by Vercel (402)** when AlgoBot polling exhausted the free quota (SPEC history). Resolved by
   moving to Fly; no longer relevant.
6. **Latent, not yet failing** (from FEATURES.md, bugs that will bite): B5 session expires after a flat 6 h with no
   proactive re-login, so the first call after expiry fails and the 15 s cooldown fails every poll for 15 s (a possible, unproven
   contributor to AlgoBot's one-ticker timeout right after its restart login; the snapshot miss is the proven cause); B7 the NSE holiday table
   ends 25 Dec 2026, so from 1 Jan 2027 holidays would count as open and fills would use stale prices; B1 no row
   lock on balance/holdings; B2 portfolio totals value a missing price at cost.
7. **AlgoBot-side Tradio trouble on record** (POSTMORTEM.md): 164 sell rejections (HTTP 422) on 29 Jun, retried for
   40 minutes. Cause was AlgoBot's churn bug (target = 0, since fixed), not Tradio; Tradio correctly refused.
   Tradio's order history was also reset on ~20 Jul (migration kept cash and holdings, not orders).

## Gaps to close in the rewrite
- No durable log: add one structured log line per price request (tickers, priced, failed, stage seconds, cause) and a
  failure counter in `/health`, so the next post-mortem has numbers beyond 33 minutes.
- Health reports RSS but not uptime or error counts since boot; add both.
- An AlgoBot-style alert that can tell "Angel down" from "snapshot miss" from "session expired": the cause string
  must be one of those three, not "timed out".

## Mapping to the fix (for DESIGN.md)
| Failure | Fix |
|---|---|
| Snapshot never deployed | Snapshot committed without `[skip ci]` (or baked in at build); symbol → token is a dict lookup, no network |
| Unbounded / 3 s session waits | Every wait bounded; one background refresh loop logs in ahead of expiry |
| Missing price shown as cost or `None` | A missing price is an error with a cause; totals are `null`, never a guess |
| Holiday table ends 25 Dec | A date set maintained in one file, test that fails when the year runs out |
| Blind to history | Counters and per-request log line, readable from `/health` |
