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
