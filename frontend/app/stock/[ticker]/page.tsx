"use client";

import { use, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import Chart from "@/components/Chart";
import OrderForm from "@/components/OrderForm";
import { api, inr, MarketStatus, Portfolio, prices } from "@/lib/api";
import { useApi } from "@/lib/use-api";

export default function StockPage({ params }: { params: Promise<{ ticker: string }> }) {
  const ticker = use(params).ticker.toUpperCase();
  const [price, setPrice] = useState<number | null>(null);
  const [priceError, setPriceError] = useState("");
  const { data: portfolio, reload, token } = useApi<Portfolio>("/api/portfolio");
  const { data: watch, reload: reloadWatch } = useApi<{ tickers: string[] }>("/api/watchlist");
  const { data: market } = useApi<MarketStatus>("/api/market/status", 60000);
  const watching = watch?.tickers.includes(ticker);

  useEffect(() => {
    const load = () =>
      prices([ticker]).then((p) => {
        setPrice(p[ticker]?.price ?? null);
        setPriceError(p[ticker]?.error ?? "");
      }).catch((e) => setPriceError(e.message));
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, [ticker]);

  const toggleWatch = () =>
    (watching ? api(`/api/watchlist/${ticker}`, token, undefined, "DELETE") : api("/api/watchlist", token, { ticker }))
      .then(reloadWatch);

  return (
    <Shell>
      <div className="mb-4 flex items-baseline gap-4">
        <h1 className="text-2xl font-bold">{ticker}</h1>
        <span className="text-2xl">{price != null ? inr(price) : "—"}</span>
        {priceError && <span className="down text-sm">{priceError}</span>}
        <button className="ml-auto text-xl" style={{ color: watching ? "var(--accent)" : "var(--muted)" }} onClick={toggleWatch}>
          {watching ? "★" : "☆"}
        </button>
      </div>
      {market && !market.open && <p className="card muted mb-4 text-sm">Market closed: {market.reason}. Orders are rejected until it opens.</p>}
      <div className="grid gap-4 md:grid-cols-[1fr_280px]">
        <Chart ticker={ticker} />
        {token && <OrderForm ticker={ticker} price={price} portfolio={portfolio} token={token} onDone={reload} />}
      </div>
    </Shell>
  );
}
