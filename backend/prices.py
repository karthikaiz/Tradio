"""Everything about market data: Angel session, symbol -> token, quotes, candles, search, market hours.

One price path: symbol -> token (dict lookup in the baked snapshot; `searchScrip` only for a symbol the snapshot
lacks) -> ONE batch `getMarketData` call -> price. Every wait is bounded by a single per-request deadline, and a
missing price is an error with a cause, never a guess. Callers never log in: a background loop does, ahead of expiry.
"""
import asyncio
import json
import logging
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pyotp
from SmartApi import SmartConnect

log = logging.getLogger("tradio.prices")
IST = timezone(timedelta(hours=5, minutes=30))

DEADLINE_S = 18.0       # whole price request; AlgoBot gives up at 20 s
CALL_S = 7.0            # one Angel call (Angel's own read timeout is ~7 s)
LOGIN_S = 20.0
SESSION_LIFE_S = 6 * 3600
RELOGIN_BEFORE_S = 600  # log in again this long before the session expires
BATCH_MAX = 50          # Angel's quote endpoint takes at most 50 tokens


class PriceError(Exception):
    def __init__(self, ticker: str, reason: str):
        self.ticker, self.reason = ticker, reason
        super().__init__(f"{ticker}: {reason}")


class UnknownSymbol(PriceError):
    pass


# ── Market hours ─────────────────────────────────────────────────────────────

OPEN_MIN, CLOSE_MIN = 9 * 60 + 15, 15 * 60 + 30
# NSE trading holidays (weekends need no entry). A test fails when the current year is missing (B7).
HOLIDAYS = {date(*d) for d in [
    (2025, 1, 26), (2025, 2, 26), (2025, 3, 14), (2025, 3, 31), (2025, 4, 10), (2025, 4, 14), (2025, 4, 18),
    (2025, 5, 1), (2025, 8, 15), (2025, 8, 27), (2025, 10, 2), (2025, 10, 21), (2025, 10, 22), (2025, 11, 5),
    (2025, 12, 25),
    (2026, 1, 26), (2026, 3, 3), (2026, 3, 26), (2026, 3, 31), (2026, 4, 3), (2026, 4, 14), (2026, 5, 1),
    (2026, 5, 28), (2026, 6, 26), (2026, 9, 14), (2026, 10, 2), (2026, 10, 20), (2026, 11, 8), (2026, 11, 10),
    (2026, 11, 24), (2026, 12, 25),
    # 2027 is tentative (NSE has not published it): dates the lists agree on, Holi/Muharram from the GoI list.
    (2027, 1, 26), (2027, 3, 10), (2027, 3, 23), (2027, 3, 26), (2027, 4, 14), (2027, 4, 15), (2027, 4, 19),
    (2027, 5, 17), (2027, 6, 16), (2027, 10, 29),
]}


def _is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in HOLIDAYS


def market_status(now: datetime | None = None) -> dict:
    """{"open", "reason", "next_open"}: the reason texts and ISO next_open are part of the API."""
    now = (now or datetime.now(IST)).astimezone(IST)
    today, minute = now.date(), now.hour * 60 + now.minute

    def open_at(d: date) -> str:
        return datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST).isoformat()

    def next_day() -> str:
        d = today
        for _ in range(14):
            d += timedelta(days=1)
            if _is_trading_day(d):
                return open_at(d)
        return ""

    if today.weekday() >= 5:
        return {"open": False, "reason": f"Market closed — {today:%A}", "next_open": next_day()}
    if today in HOLIDAYS:
        return {"open": False, "reason": "Market closed — public holiday", "next_open": next_day()}
    if minute < OPEN_MIN:
        return {"open": False, "reason": "Market not yet open — trading starts at 9:15 AM IST",
                "next_open": open_at(today)}
    if minute >= CLOSE_MIN:
        return {"open": False, "reason": "Market closed — trading ended at 3:30 PM IST", "next_open": next_day()}
    return {"open": True, "reason": "", "next_open": None}


# ── Angel session ────────────────────────────────────────────────────────────

class Session:
    """The one logged-in SmartConnect. `client()` never logs in: it returns the live session or fails at once."""

    def __init__(self):
        self._client = None
        self.expires_at = 0.0
        self.last_error = "not logged in yet"

    def client(self):
        if self._client is None or time.time() >= self.expires_at:
            raise RuntimeError(f"Angel session not ready: {self.last_error}")
        return self._client

    async def login(self):
        def do():
            api = SmartConnect(api_key=os.environ["ANGEL_API_KEY"])
            totp = pyotp.TOTP(os.environ["ANGEL_TOTP_SECRET"]).now()
            resp = api.generateSession(os.environ["ANGEL_CLIENT_ID"], os.environ["ANGEL_PASSWORD"], totp)
            if not resp.get("status"):
                raise RuntimeError(f"Angel login failed: {resp.get('message', 'unknown')}")
            return api

        try:
            self._client = await asyncio.wait_for(asyncio.to_thread(do), LOGIN_S)
        except Exception as e:
            self.last_error = str(e) or type(e).__name__
            raise
        self.expires_at = time.time() + SESSION_LIFE_S
        log.info("Angel session established")

    async def keep_alive(self):
        """Run for the life of the app: log in now, then again before each expiry; retry a failure after 30 s."""
        while True:
            try:
                await self.login()
                await asyncio.sleep(SESSION_LIFE_S - RELOGIN_BEFORE_S)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("Angel login failed (%s); retrying in 30 s", e)
                await asyncio.sleep(30)


session = Session()


class _DropSecrets(logging.Filter):
    """SmartApi logs whole login payloads (client code, password, TOTP) on errors; never let those out."""

    def filter(self, record):
        text = record.getMessage().lower()
        return not any(k in text for k in ("password", "totp", "jwttoken", "refreshtoken", "feedtoken"))


for _name in ("SmartApi", "logzero_default"):
    logging.getLogger(_name).addFilter(_DropSecrets())


async def _call(fn, *args, timeout: float):
    """One blocking Angel call in a thread, bounded."""
    return await asyncio.wait_for(asyncio.to_thread(fn, *args), max(timeout, 0.01))


# ── Instruments (symbol -> token) ────────────────────────────────────────────

SNAPSHOT = Path(__file__).parent / "app" / "data" / "instruments.json"
_snap = json.loads(SNAPSHOT.read_text())
tokens: dict[str, str] = dict(_snap["tokens"])   # "RELIANCE" -> "2885"; grows with on-demand lookups
names: dict[str, str] = _snap["names"]
_absent: dict[str, float] = {}                   # symbol Angel said does not exist -> retry-after time
ABSENT_TTL_S = 600


async def _resolve(symbols: list[str], budget: float) -> None:
    """Look symbols the snapshot lacks up through searchScrip, within `budget` seconds in total."""
    end = time.monotonic() + budget
    client = session.client()
    for s in symbols:
        if s in tokens or _absent.get(s, 0) > time.monotonic():
            continue
        resp = await _call(client.searchScrip, "NSE", s, timeout=min(4.0, end - time.monotonic()))
        row = next((r for r in resp.get("data") or []
                    if r.get("exchange") == "NSE" and str(r.get("tradingsymbol", "")).upper() == f"{s}-EQ"), None)
        if row and row.get("symboltoken"):
            tokens[s] = str(row["symboltoken"])
        elif resp.get("status"):
            _absent[s] = time.monotonic() + ABSENT_TTL_S


# ── Quotes ───────────────────────────────────────────────────────────────────

stats = {"requests": 0, "tickers_failed": 0, "last_total_s": 0.0}   # reported by /health


async def get_quotes(tickers: list[str]) -> tuple[dict[str, dict], dict[str, str]]:
    """({ticker: {"price", "prev_close", "as_of"}}, {ticker: reason}) for every requested ticker, within DEADLINE_S."""
    t0 = time.monotonic()
    left = lambda: DEADLINE_S - (time.monotonic() - t0)  # noqa: E731
    wanted = list(dict.fromkeys(t.upper() for t in tickers))
    quotes: dict[str, dict] = {}
    errors: dict[str, str] = {}

    try:
        await _resolve([t for t in wanted if t not in tokens], min(5.0, left()))
    except Exception as e:
        log.warning("Symbol lookup failed: %s", e)
        lookup_error = f"Symbol lookup unavailable: {str(e) or type(e).__name__}"
    else:
        lookup_error = ""
    by_token = {}
    for t in wanted:
        if t in tokens:
            by_token[tokens[t]] = t
        else:
            errors[t] = "Symbol not found on NSE" if _absent.get(t, 0) > time.monotonic() else (
                lookup_error or "Symbol lookup unavailable: timed out")

    ids = list(by_token)
    for i in range(0, len(ids), BATCH_MAX):
        chunk = ids[i:i + BATCH_MAX]
        rows, why = await _fetch(chunk, left)
        for tok in chunk:
            ticker = by_token[tok]
            row = rows.get(tok)
            try:
                price = float(row["ltp"]) if row else None
            except (KeyError, TypeError, ValueError):
                price = None
            if why:
                errors[ticker] = why
            elif row is None:
                errors[ticker] = "Ticker missing from batch quote response"
            elif price is None or price <= 0:
                errors[ticker] = "Quote returned no usable ltp"
            else:
                prev = row.get("close")
                quotes[ticker] = {"price": price, "prev_close": float(prev) if prev else None,
                                  "as_of": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                  # extras for the UI's market lists and the coach; not part of any API contract
                                  "volume": int(row.get("tradeVolume") or 0),
                                  "year_high": row.get("52WeekHigh"), "year_low": row.get("52WeekLow")}

    total = time.monotonic() - t0
    stats["requests"] += 1
    stats["tickers_failed"] += len(errors)
    stats["last_total_s"] = round(total, 2)
    log.info("quotes: %d asked, %d priced, %d failed, %.2fs", len(wanted), len(quotes), len(errors), total)
    return quotes, errors


async def _fetch(tokens_: list[str], left) -> tuple[dict[str, dict], str]:
    """One getMarketData call, retried once while time remains. Returns ({token: row}, failure reason or '')."""
    why = ""
    for attempt in range(2):
        if left() <= 0:
            return {}, why or "Ran out of the time budget before quoting"
        try:
            client = session.client()
            resp = await _call(client.getMarketData, "FULL", {"NSE": tokens_}, timeout=min(CALL_S, left()))
            if resp.get("status"):
                return {str(r.get("symbolToken")): r for r in resp.get("data", {}).get("fetched") or []}, ""
            why = resp.get("message") or "API error"
        except Exception as e:
            why = str(e) or type(e).__name__   # "" for a bare asyncio timeout
            if isinstance(e, asyncio.TimeoutError):
                why = f"Angel quote timed out after {CALL_S:.0f}s"
        if attempt == 0 and left() > 0.5:
            await asyncio.sleep(0.5)
    return {}, why


async def get_price(ticker: str) -> float:
    """One live price or PriceError(ticker, reason): what a fill is made at."""
    quotes, errors = await get_quotes([ticker])
    t = ticker.upper()
    if t not in quotes:
        raise PriceError(t, errors.get(t, "No quote returned"))
    return quotes[t]["price"]


# ── Candles and search ───────────────────────────────────────────────────────

PERIODS = {"1d": (1, "FIVE_MINUTE"), "5d": (5, "FIFTEEN_MINUTE"), "1mo": (30, "ONE_DAY"),
           "3mo": (90, "ONE_DAY"), "6mo": (180, "ONE_DAY"), "1y": (365, "ONE_DAY")}


async def history(ticker: str, period: str) -> dict:
    ticker = ticker.upper()
    days, interval = PERIODS[period]
    try:
        await _resolve([ticker], 5.0)
    except Exception as e:
        raise PriceError(ticker, str(e) or type(e).__name__) from e
    if ticker not in tokens:
        raise UnknownSymbol(ticker, "Symbol not found")
    now = datetime.now(IST)
    fmt = "%Y-%m-%d %H:%M"
    try:
        resp = await _call(session.client().getCandleData, {
            "exchange": "NSE", "symboltoken": tokens[ticker], "interval": interval,
            "fromdate": (now - timedelta(days=days)).strftime(fmt), "todate": now.strftime(fmt)}, timeout=CALL_S)
    except Exception as e:
        raise PriceError(ticker, str(e) or type(e).__name__) from e
    if not resp.get("status"):
        raise PriceError(ticker, "Historical data unavailable")
    candles = [{"time": int(datetime.fromisoformat(r[0]).timestamp()), "open": round(float(r[1]), 2),
                "high": round(float(r[2]), 2), "low": round(float(r[3]), 2), "close": round(float(r[4]), 2),
                "volume": int(r[5])} for r in resp.get("data") or []]
    return {"ticker": ticker, "period": period, "interval": interval, "candles": candles}


async def search(q: str) -> list[dict]:
    """NSE symbols matching q; an unreachable Angel is an empty list (search is a convenience)."""
    try:
        resp = await _call(session.client().searchScrip, "NSE", q, timeout=CALL_S)
    except Exception as e:
        log.warning("search %r failed: %s", q, e)
        return []
    out: dict[str, dict] = {}
    for r in (resp.get("data") or []) if resp.get("status") else []:
        sym = str(r.get("tradingsymbol", "")).replace("-EQ", "").upper()
        if r.get("exchange") == "NSE" and sym and sym not in out:
            out[sym] = {"ticker": sym, "name": names.get(sym) or sym, "exchange": "NSE"}
    return list(out.values())
