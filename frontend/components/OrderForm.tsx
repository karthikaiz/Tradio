"use client";

import { useState } from "react";
import { api, inr, Portfolio } from "@/lib/api";

/** Market buy/sell. The fill price comes from the server; the price shown here is only an estimate. */
export default function OrderForm({ ticker, price, portfolio, token, onDone }: {
  ticker: string; price: number | null; portfolio: Portfolio | null; token: string; onDone: () => void;
}) {
  const [qty, setQty] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const n = parseInt(qty, 10);
  const held = portfolio?.holdings.find((h) => h.ticker === ticker)?.quantity ?? 0;

  async function trade(side: "buy" | "sell") {
    setBusy(true);
    try {
      const r = await api<{ quantity: number; execution_price: number }>(`/api/trade/${side}`, token, { ticker, quantity: n });
      setMsg({ ok: true, text: `${side === "buy" ? "Bought" : "Sold"} ${r.quantity} @ ${inr(r.execution_price)}` });
      setQty("");
      onDone();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    }
    setBusy(false);
  }

  const valid = n > 0 && !busy;
  return (
    <div className="card flex flex-col gap-3">
      <div className="muted flex justify-between text-sm">
        <span>Cash {inr(portfolio?.available_balance, 0)}</span><span>Held {held}</span>
      </div>
      <input className="input" type="number" min={1} placeholder="Quantity" value={qty} onChange={(e) => setQty(e.target.value)} />
      <p className="muted text-sm">Estimate: {price && n > 0 ? inr(price * n) : "—"}</p>
      <div className="flex gap-2">
        <button className="btn flex-1" style={{ background: "var(--up)" }} disabled={!valid} onClick={() => trade("buy")}>Buy</button>
        <button className="btn flex-1" style={{ background: "var(--down)" }} disabled={!valid || n > held} onClick={() => trade("sell")}>Sell</button>
      </div>
      {msg && <p className={`text-sm ${msg.ok ? "up" : "down"}`}>{msg.text}</p>}
    </div>
  );
}
