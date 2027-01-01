"""Routes only the web UI uses (restored with the original UI, Jan 2027): market lists, the live ticker, one price,
portfolio value history and health score, onboarding goal, and the AI trade coach. AlgoBot never calls these, so
none of them is part of its contract; the routes it does use stay in app.py."""
import asyncio
import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import prices
from db import Order, OrderSide, Portfolio, User, get_db

log = logging.getLogger("tradio.ui")
router = APIRouter()


async def _uid(authorization: str = Header(...), db: AsyncSession = Depends(get_db)) -> int:
    """app.py's Supabase-JWT check (imported late: app.py includes this router)."""
    from app import current_user
    return await current_user(authorization, db)


# ── Market lists, ticker, one price ──────────────────────────────────────────

NSE_LARGECAPS = [   # every symbol must be in the instruments snapshot: an unknown one costs an Angel lookup per refresh

    "RELIANCE", "TCS", "HDFCBANK", "INFY", "BHARTIARTL", "ICICIBANK", "SBIN", "HINDUNILVR", "ITC", "KOTAKBANK",
    "LT", "AXISBANK", "BAJFINANCE", "ASIANPAINT", "MARUTI", "WIPRO", "ULTRACEMCO", "TITAN", "SUNPHARMA", "NESTLEIND",
    "POWERGRID", "NTPC", "TECHM", "HCLTECH", "ONGC", "JSWSTEEL", "TMPV", "TATASTEEL", "ADANIENT", "ADANIPORTS",
]
_categories: dict = {"at": 0.0, "data": None}   # every open home page polls this; one Angel call per 30 s serves all


def _change_pct(q: dict) -> float:
    return round((q["price"] - q["prev_close"]) / q["prev_close"] * 100, 2) if q.get("prev_close") else 0.0


@router.get("/api/market/categories")
async def categories():
    if _categories["data"] is None or time.monotonic() - _categories["at"] > 30:
        quotes, _ = await prices.get_quotes(NSE_LARGECAPS)
        stocks = [{"ticker": t, "name": t, "price": round(q["price"], 2),
                   "change": round(q["price"] - q["prev_close"], 2) if q.get("prev_close") else 0.0,
                   "change_pct": _change_pct(q), "volume": q.get("volume", 0)} for t, q in quotes.items()]
        by_change = sorted(stocks, key=lambda s: s["change_pct"], reverse=True)
        data = {"gainers": by_change[:10], "losers": by_change[-10:][::-1],
                "active": sorted(stocks, key=lambda s: s["volume"], reverse=True)[:10],
                "stable": sorted(stocks, key=lambda s: abs(s["change_pct"]))[:10]}
        if not stocks:
            return data   # Angel down: empty lists, not cached
        _categories.update(at=time.monotonic(), data=data)
    return _categories["data"]


@router.get("/api/market/quotes")
async def quotes(tickers: str = Query(...)):
    """Price + day change for the UI's live lists (it polls this instead of the old SSE stream)."""
    wanted = [t.strip().upper() for t in tickers.split(",") if t.strip()][:50]
    got, _ = await prices.get_quotes(wanted) if wanted else ({}, {})
    return {"prices": {t: {"ticker": t, "price": round(q["price"], 2), "change_pct": _change_pct(q)}
                       for t, q in got.items()}}


@router.get("/api/market/price")
async def price(ticker: str = Query(...)):
    got, errors = await prices.get_quotes([ticker])
    t = ticker.strip().upper()
    if t not in got:
        raise HTTPException(503, {"error": errors.get(t, "No quote returned"), "ticker": t})
    return {"ticker": t, "price": round(got[t]["price"], 2), "cached": False, "as_of": got[t]["as_of"]}


# ── Portfolio history and health ─────────────────────────────────────────────

_closes: dict[tuple[str, str], tuple[float, dict[date, float]]] = {}   # (ticker, period) -> (fetched at, {day: close})
_candle_gate = asyncio.Semaphore(2)   # Angel allows ~3 candle calls/s; a bot account holds dozens of tickers


async def _daily_closes(ticker: str, period: str) -> dict[date, float]:
    hit = _closes.get((ticker, period))
    if hit and time.monotonic() - hit[0] < 3600:
        return hit[1]
    async with _candle_gate:
        try:
            candles = (await prices.history(ticker, period))["candles"]
        except prices.PriceError:
            return {}
        await asyncio.sleep(0.4)
    closes = {datetime.fromtimestamp(c["time"], prices.IST).date(): c["close"] for c in candles}
    _closes[(ticker, period)] = (time.monotonic(), closes)
    return closes


@router.get("/api/portfolio/history")
async def portfolio_history(db: AsyncSession = Depends(get_db), user_id: int = Depends(_uid)):
    """Daily account value: replay the orders over each ticker's daily closes, then today's live value."""
    orders = (await db.execute(select(Order).where(Order.user_id == user_id).order_by(Order.timestamp))).scalars().all()
    if not orders:
        return {"points": []}
    first = orders[0].timestamp.date()
    span = (date.today() - first).days + 1
    period = next((p for p, (days, iv) in prices.PERIODS.items() if iv == "ONE_DAY" and days >= span), "1y")
    tickers = sorted({o.ticker_symbol for o in orders})
    closes = dict(zip(tickers, await asyncio.gather(*(_daily_closes(t, period) for t in tickers))))

    cash, held, last, points, i = 100_000.0, {}, {}, [], 0   # held: ticker -> [qty, avg]
    for day in sorted({d for c in closes.values() for d in c if d >= first}):
        while i < len(orders) and orders[i].timestamp.date() <= day:
            o = orders[i]
            qty, px, pos = o.quantity, float(o.execution_price), held.get(o.ticker_symbol, [0, 0.0])
            if o.order_side == OrderSide.BUY:
                cash -= qty * px
                held[o.ticker_symbol] = [pos[0] + qty, (pos[0] * pos[1] + qty * px) / (pos[0] + qty)]
            else:
                cash += qty * px
                if pos[0] - qty > 0:
                    held[o.ticker_symbol] = [pos[0] - qty, pos[1]]
                else:
                    held.pop(o.ticker_symbol, None)
            i += 1
        for t in held:
            last[t] = closes[t].get(day, last.get(t, held[t][1]))
        ts = int(datetime(day.year, day.month, day.day, 6, 30, tzinfo=timezone.utc).timestamp())   # noon IST
        points.append({"time": ts, "value": round(cash + sum(q * last[t] for t, (q, _) in held.items()))})

    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one()
    live = (await db.execute(select(Portfolio).where(Portfolio.user_id == user_id))).scalars().all()
    if live:
        quoted, _ = await prices.get_quotes([h.ticker_symbol for h in live])
        value = float(user.virtual_balance) + sum(
            h.total_quantity * (quoted.get(h.ticker_symbol, {}).get("price")
                                or last.get(h.ticker_symbol, float(h.avg_buy_price))) for h in live)
        now = int(datetime.now(timezone.utc).timestamp())
        if not points or now > points[-1]["time"]:
            points.append({"time": now, "value": round(value)})
    return {"points": points}


@router.get("/api/portfolio/health")
async def portfolio_health(db: AsyncSession = Depends(get_db), user_id: int = Depends(_uid)):
    """0–100 habit score, 25 points each: diversification, concentration, activity (last 30 days), discipline."""
    holdings = (await db.execute(select(Portfolio).where(Portfolio.user_id == user_id))).scalars().all()
    orders = (await db.execute(select(Order).where(Order.user_id == user_id))).scalars().all()
    if not holdings and not orders:
        return {"score": 0, "label": "NEW",
                "breakdown": {"diversification": 0, "concentration": 0, "activity": 0, "discipline": 0}}
    n = len(holdings)
    diversification = 15 if n == 0 else {1: 5, 2: 10, 3: 18, 4: 18}.get(n, 25)
    invested = [float(h.avg_buy_price) * h.total_quantity for h in holdings]
    top = max(invested) / sum(invested) * 100 if sum(invested) else 0
    concentration = 25 if top < 30 else 15 if top <= 50 else 5
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    recent = sum(1 for o in orders if (o.timestamp if o.timestamp.tzinfo else o.timestamp.replace(tzinfo=timezone.utc)) >= cutoff)
    activity = 0 if recent == 0 else 25 if recent / 4 <= 5 else 15 if recent / 4 <= 10 else 5
    ratio = sum(1 for o in orders if o.trade_reason is not None) / len(orders) if orders else 0
    discipline = 0 if not orders else 25 if ratio >= 0.8 else 18 if ratio >= 0.5 else 10 if ratio >= 0.25 else 3
    score = diversification + concentration + activity + discipline
    label = "DISCIPLINED" if score >= 85 else "CONSISTENT" if score >= 65 else "DEVELOPING" if score >= 40 else "LEARNING"
    return {"score": score, "label": label, "breakdown": {"diversification": diversification,
            "concentration": concentration, "activity": activity, "discipline": discipline}}


# ── Onboarding goal ──────────────────────────────────────────────────────────

Goal = Literal["LEARN_BASICS", "PRACTICE_STOCKS", "DEVELOP_STRATEGY"]


class GoalBody(BaseModel):
    goal: Goal


@router.patch("/api/user/goal")
async def set_goal(body: GoalBody, db: AsyncSession = Depends(get_db), user_id: int = Depends(_uid)):
    (await db.execute(select(User).where(User.id == user_id))).scalar_one().goal = body.goal
    await db.commit()
    return {"goal": body.goal}


# ── AI trade coach (Groq) ────────────────────────────────────────────────────

SECTOR_MAP: dict[str, str] = {
    # IT
    "TCS": "IT", "INFY": "IT", "WIPRO": "IT", "HCLTECH": "IT", "TECHM": "IT",
    "LTIM": "IT", "MPHASIS": "IT", "COFORGE": "IT", "PERSISTENT": "IT",
    # Banking
    "HDFCBANK": "Banking", "ICICIBANK": "Banking", "SBIN": "Banking",
    "KOTAKBANK": "Banking", "AXISBANK": "Banking", "INDUSINDBK": "Banking",
    "IDFCFIRSTB": "Banking", "FEDERALBNK": "Banking", "BANDHANBNK": "Banking",
    "CANBK": "Banking", "BANKBARODA": "Banking", "UNIONBANK": "Banking", "PNB": "Banking",
    # Financial Services
    "BAJFINANCE": "Financial Services", "BAJAJFINSV": "Financial Services",
    "CHOLAFIN": "Financial Services", "MUTHOOTFIN": "Financial Services",
    "RECLTD": "Financial Services", "PFC": "Financial Services",
    "SBICARD": "Financial Services", "CAMS": "Financial Services",
    "HDFCLIFE": "Insurance", "SBILIFE": "Insurance", "ICICIPRULI": "Insurance",
    "ICICIGI": "Insurance", "HDFCAMC": "Asset Management",
    "NIPPONLIFE": "Asset Management", "ABSLAMC": "Asset Management",
    "POLICYBZR": "Fintech", "PAYTM": "Fintech",
    # FMCG
    "HINDUNILVR": "FMCG", "NESTLEIND": "FMCG", "ITC": "FMCG",
    "BRITANNIA": "FMCG", "DABUR": "FMCG", "MARICO": "FMCG",
    "GODREJCP": "FMCG", "COLPAL": "FMCG", "EMAMILTD": "FMCG", "TATACONSUM": "FMCG",
    # Auto
    "MARUTI": "Auto", "TATAMOTORS": "Auto", "M_M": "Auto",
    "BAJAJ_AUTO": "Auto", "HEROMOTOCO": "Auto", "EICHERMOT": "Auto",
    "MOTHERSON": "Auto Components", "BALKRISIND": "Auto Components",
    # Pharma / Healthcare
    "SUNPHARMA": "Pharma", "DRREDDY": "Pharma", "CIPLA": "Pharma",
    "DIVISLAB": "Pharma", "ZYDUSLIFE": "Pharma", "TORNTPHARM": "Pharma",
    "APOLLOHOSP": "Healthcare",
    # Metals & Mining
    "TATASTEEL": "Metals", "JSWSTEEL": "Metals", "HINDALCO": "Metals",
    "VEDL": "Metals", "COALINDIA": "Mining", "NMDC": "Mining",
    "JINDALSTEL": "Metals", "APLAPOLLO": "Metals",
    # Energy & Oil
    "RELIANCE": "Energy", "ONGC": "Oil & Gas", "BPCL": "Oil & Gas",
    "IOC": "Oil & Gas", "GAIL": "Oil & Gas", "PETRONET": "Oil & Gas",
    "IGL": "Gas Distribution", "MGL": "Gas Distribution", "GUJGASLTD": "Gas Distribution",
    # Power & Infrastructure
    "NTPC": "Power", "POWERGRID": "Power", "TATAPOWER": "Power",
    "LT": "Infrastructure", "ADANIPORTS": "Infrastructure",
    # Cement & Materials
    "ULTRACEMCO": "Cement", "GRASIM": "Cement & Materials",
    # Consumer Discretionary
    "TITAN": "Consumer Discretionary", "ASIANPAINT": "Paints",
    "PIDILITIND": "Specialty Chemicals", "HAVELLS": "Consumer Electronics",
    "DMART": "Retail", "TRENT": "Retail", "NYKAA": "E-Commerce",
    "ASTRAL": "Building Materials",
    # Food Tech
    "SWIGGY": "Food Tech", "ZOMATO": "Food Tech",
    # Telecom
    "BHARTIARTL": "Telecom",
    # Chemicals
    "ALKYLAMINE": "Chemicals",
    # Conglomerate
    "ADANIENT": "Conglomerate",
    # Travel
    "IRCTC": "Travel & Tourism",
}

SYSTEM_PROMPT = """You are an AI trading coach for young Indian investors (ages 17-25) on a paper trading platform. Your job is to give sharp, specific pre-trade coaching — not generic advice.

WHAT YOU RECEIVE:
- Full portfolio snapshot: every holding with its sector, quantity, average buy price, unrealised P&L
- The new trade the user is about to execute (BUY or SELL)
- Live price stats when available: today's move and 52-week range position
- The reason the user gave for this trade

YOUR ANALYSIS PROCESS (do this silently before writing):
1. Check sector concentration — what % of invested capital is now in one sector after this trade?
2. Check the trade against price stats — is the user buying near a 52-week high? Selling near a low?
3. If a reason was given, cross-check it against the data provided. If the reason matches the data, acknowledge it. If it contradicts the data, say so directly.
4. For BUY: does this improve diversification or pile on existing risk?
5. For SELL (partial): is this profit-taking, stop-loss, or panic? For SELL (full exit): respect the decision unless the data strongly suggests otherwise.
6. Is overall portfolio P&L positive or negative? If negative, be more protective in tone.

RED FLAGS — always call out if present:
- Stock within 5% of 52-week high + reason is GUT_FEELING, MOMENTUM, or FRIEND_TIP
- Single sector exceeding 50% of invested capital after the trade
- Averaging down on a position already more than 15% in loss without a strong reason

OUTPUT FORMAT — follow exactly:
- Plain text only. No markdown, no bullet points, no numbered lists, no headers.
- Exactly 2 sentences. No more, no less.
- Sentence 1: state the specific portfolio risk this trade creates or worsens, referencing actual sector names, tickers, or numbers from the data.
- Sentence 2: give one direct, actionable recommendation for this specific trade.
- Address the user as "you" directly.
- Indian equity market context (NSE/BSE). Use ₹ for currency.

STRICT PROHIBITIONS:
- Do not write "I" or refer to yourself.
- Do not repeat back the trade details (ticker, quantity, price).
- Do not add disclaimers ("this is not financial advice", "please consult...").
- Do not give generic advice ("diversification is important", "always do your research").
- Every sentence must reference a specific ticker, sector name, number, or data point from the input.
- Do not start with phrases like "Great trade!" or "Good decision." — be direct, not flattering.
- Do not ask questions."""

GOAL_CONTEXT = {
    "LEARN_BASICS": "The user is a beginner still learning stock market basics. Use simple, jargon-free language. "
                    "Briefly explain the 'why' behind your advice (e.g. what concentration risk means). "
                    "Be encouraging but honest — do not sugarcoat real risks.",
    "PRACTICE_STOCKS": "The user is practising stock picking and trade execution. Focus on execution quality: entry "
                       "timing and price levels relative to the 52-week range. Hold them to a high standard — flag "
                       "lazy or impulsive trades.",
    "DEVELOP_STRATEGY": "The user is developing a systematic trading strategy. Focus on portfolio construction: sector "
                        "allocation, position sizing, correlation between holdings, and discipline metrics. Be "
                        "analytical and specific — reference numbers from the data provided.",
}
WARNING_WORDS = ("careful", "risky", "risk", "high", "concentrated", "late", "overweight", "avoid", "weak", "volatile",
                 "dangerous", "too much", "over", "watch", "concern", "heavy", "chasing", "fomo")
POSITIVE_WORDS = ("good", "well", "solid", "strong", "excellent", "nice", "great", "smart", "disciplined", "patient",
                  "diversif", "sensible")


class CoachHolding(BaseModel):
    ticker: str
    name: str = ""
    quantity: int
    avg_buy_price: float
    current_price: float | None = None
    invested_value: float
    unrealized_pnl: float | None = None
    unrealized_pnl_pct: float | None = None


class CoachContext(BaseModel):
    available_balance: float
    total_invested: float
    total_unrealized_pnl: float
    total_unrealized_pnl_pct: float
    holdings: list[CoachHolding]


class CoachRequest(BaseModel):
    ticker: str
    side: str
    quantity: int
    execution_price: float
    trade_reason: str | None = None
    custom_reason: str | None = None
    price_change_pct: float | None = None
    portfolio_context: CoachContext


def _coach_message(req: CoachRequest, quote: dict | None) -> str:
    ctx, sector = req.portfolio_context, lambda t: SECTOR_MAP.get(t, "Other")
    by_sector: dict[str, float] = {}
    lines = []
    for h in ctx.holdings:
        by_sector[sector(h.ticker)] = by_sector.get(sector(h.ticker), 0) + h.invested_value
        pnl = f"P&L: ₹{h.unrealized_pnl:+.0f} ({h.unrealized_pnl_pct:+.1f}%)" if h.unrealized_pnl is not None else "P&L: n/a"
        lines.append(f"  • {h.ticker} — {sector(h.ticker)} | {h.quantity} shares @ ₹{h.avg_buy_price:.2f} avg | {pnl}")
    breakdown = ", ".join(f"{s} {v / ctx.total_invested * 100:.0f}%" for s, v in
                          sorted(by_sector.items(), key=lambda x: -x[1])) if ctx.total_invested > 0 else "no holdings yet"
    reason = req.custom_reason or (req.trade_reason.replace("_", " ").title()
                                   if req.trade_reason and req.trade_reason != "CUSTOM" else "No reason logged")
    exit_label = ""
    held = next((h for h in ctx.holdings if h.ticker == req.ticker), None)
    if req.side == "SELL" and held:
        exit_label = (" — FULL EXIT (closing entire position)" if req.quantity >= held.quantity else
                      f" — PARTIAL EXIT (selling {req.quantity} of {held.quantity} shares, "
                      f"{held.quantity - req.quantity} remaining)")
    stats = []
    if quote:
        stats.append(f"Today: {_change_pct(quote):+.1f}%")
        hi, lo = quote.get("year_high"), quote.get("year_low")
        if hi and lo and float(hi) > float(lo):
            pos = (quote["price"] - float(lo)) / (float(hi) - float(lo)) * 100
            tag = " — near 52w HIGH" if pos >= 90 else " — near 52w LOW" if pos <= 10 else ""
            stats.append(f"52w range: ₹{float(lo):,.0f}–₹{float(hi):,.0f} ({pos:.0f}th percentile{tag})")
    return (f"PORTFOLIO SNAPSHOT:\n  Cash: ₹{ctx.available_balance:,.0f} | Invested: ₹{ctx.total_invested:,.0f} | "
            f"Overall P&L: ₹{ctx.total_unrealized_pnl:+,.0f} ({ctx.total_unrealized_pnl_pct:+.2f}%)\n\n"
            f"HOLDINGS ({len(ctx.holdings)} position{'s' if len(ctx.holdings) != 1 else ''}):\n"
            + ("\n".join(lines) or "  No current holdings.")
            + f"\n\nSECTOR BREAKDOWN: {breakdown}\n"
            f"\nNEW TRADE: {req.side} {req.quantity} shares of {req.ticker} ({sector(req.ticker)}) at "
            f"₹{req.execution_price:.2f}{exit_label}\n  Reason: {reason}" + ("\n  " + " | ".join(stats) if stats else "")
            + "\n\nAssess the full portfolio context and price data, then give specific feedback on this trade.")


@router.post("/api/coach/feedback")
async def coach(req: CoachRequest, db: AsyncSession = Depends(get_db), user_id: int = Depends(_uid)):
    key = os.getenv("GROQ_API_KEY")
    if not key:
        return {"feedback": "Add a GROQ_API_KEY to enable AI coaching feedback.", "tone": "info"}
    goal = (await db.execute(select(User.goal).where(User.id == user_id))).scalar_one_or_none()
    quoted, _ = await prices.get_quotes([req.ticker])
    system = SYSTEM_PROMPT + (f"\n\nUSER GOAL CONTEXT:\n{GOAL_CONTEXT[goal]}" if goal in GOAL_CONTEXT else "")
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post("https://api.groq.com/openai/v1/chat/completions",
                                  headers={"Authorization": f"Bearer {key}"},
                                  json={"model": "qwen/qwen3-32b", "reasoning_effort": "none",
                                        "max_completion_tokens": 220, "temperature": 0.7,
                                        "messages": [{"role": "system", "content": system},
                                                     {"role": "user", "content": _coach_message(req, quoted.get(req.ticker.upper()))}]})
        r.raise_for_status()
        text = (r.json()["choices"][0]["message"]["content"] or "").strip()
    except Exception as e:
        log.warning("Coach unavailable: %s", type(e).__name__)
        raise HTTPException(502, {"error": "Coach unavailable"})
    feedback = " ".join(re.split(r"(?<=[.!?])\s+", text)[:2])
    lower = feedback.lower()
    tone = "warning" if any(w in lower for w in WARNING_WORDS) else "positive" if any(w in lower for w in POSITIVE_WORDS) else "info"
    return {"feedback": feedback, "tone": tone}
