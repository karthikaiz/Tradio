export interface Holding {
  ticker: string; quantity: number; avg_buy_price: number; current_price: number | null;
  invested_value: number; current_value: number | null; unrealized_pnl: number | null;
  unrealized_pnl_pct: number | null; error: string | null;
}
export interface Portfolio {
  available_balance: number; total_invested: number; total_current_value: number;
  total_unrealized_pnl: number; total_unrealized_pnl_pct: number; total_realized_pnl: number;
  holdings: Holding[];
}
export interface Order {
  order_id: number; ticker: string; side: "BUY" | "SELL"; quantity: number;
  execution_price: number; realized_pnl: number | null; timestamp: string;
}
export interface PriceEntry { price: number | null; as_of: string | null; error: string | null }
export interface Candle { time: number; open: number; high: number; low: number; close: number }
export interface SearchResult { ticker: string; name: string; exchange: string }
export interface MarketStatus { open: boolean; reason: string; next_open: string | null }

/** Backend errors arrive as {detail: {error, ...}} (trade, history) or {detail: "text"} (everything else). */
export class ApiError extends Error {}

export async function api<T>(path: string, token?: string, body?: unknown, method?: string): Promise<T> {
  const res = await fetch(path, {
    method: method ?? (body ? "POST" : "GET"),
    headers: { "Content-Type": "application/json", ...(token && { Authorization: `Bearer ${token}` }) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    const { detail } = await res.json().catch(() => ({ detail: null }));
    const text = typeof detail === "string" ? detail : detail?.error;
    throw new ApiError(text ? `${text}${detail?.reason ? `: ${detail.reason}` : ""}` : `Request failed (${res.status})`);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

export const prices = (tickers: string[]) =>
  api<{ prices: Record<string, PriceEntry> }>(`/api/market/multi-price?tickers=${tickers.join(",")}`).then((r) => r.prices);

export const inr = (v: number | null | undefined, digits = 2) =>
  v == null ? "—" : new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: digits }).format(v);
