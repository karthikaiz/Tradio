"use client";

import Link from "next/link";
import Shell from "@/components/Shell";
import { inr, Order, Portfolio } from "@/lib/api";
import { useApi } from "@/lib/use-api";

const pnl = (v: number | null) => <span className={v == null ? "muted" : v >= 0 ? "up" : "down"}>{inr(v)}</span>;

export default function PortfolioPage() {
  const { data: p, error } = useApi<Portfolio>("/api/portfolio", 10000);
  const { data: orders } = useApi<Order[]>("/api/orders?limit=50", 10000);
  return (
    <Shell>
      {error && <p className="down mb-3 text-sm">{error}</p>}
      {p && (
        <>
          <div className="card mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
            {[["Cash", inr(p.available_balance)], ["Invested", inr(p.total_invested)], ["Value", inr(p.total_current_value)]].map(([k, v]) => (
              <div key={k}><div className="muted text-xs">{k}</div>{v}</div>
            ))}
            <div><div className="muted text-xs">Unrealized</div>{pnl(p.total_unrealized_pnl)}</div>
            <div><div className="muted text-xs">Realized</div>{pnl(p.total_realized_pnl)}</div>
          </div>
          <div className="card mb-4 overflow-x-auto">
            <table className="w-full">
              <thead><tr><th>Ticker</th><th>Qty</th><th>Avg</th><th>Price</th><th>P&L</th></tr></thead>
              <tbody>
                {p.holdings.map((h) => (
                  <tr key={h.ticker}>
                    <td><Link href={`/stock/${h.ticker}`} className="font-semibold">{h.ticker}</Link></td>
                    <td>{h.quantity}</td><td>{inr(h.avg_buy_price)}</td>
                    <td>{h.current_price == null ? <span className="down text-sm">{h.error ?? "no price"}</span> : inr(h.current_price)}</td>
                    <td>{pnl(h.unrealized_pnl)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!p.holdings.length && <p className="muted">No holdings.</p>}
          </div>
        </>
      )}
      <div className="card overflow-x-auto">
        <table className="w-full">
          <thead><tr><th>Time</th><th>Side</th><th>Ticker</th><th>Qty</th><th>Price</th><th>Realized</th></tr></thead>
          <tbody>
            {orders?.map((o) => (
              <tr key={o.order_id}>
                <td className="muted">{new Date(o.timestamp).toLocaleString("en-IN")}</td>
                <td className={o.side === "BUY" ? "up" : "down"}>{o.side}</td>
                <td>{o.ticker}</td><td>{o.quantity}</td><td>{inr(o.execution_price)}</td>
                <td>{o.realized_pnl == null ? "" : pnl(o.realized_pnl)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Shell>
  );
}
