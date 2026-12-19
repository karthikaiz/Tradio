"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Shell from "@/components/Shell";
import Search from "@/components/Search";
import { api, inr, prices, PriceEntry } from "@/lib/api";
import { useApi } from "@/lib/use-api";

export default function Dashboard() {
  const router = useRouter();
  const { data, error, reload, token } = useApi<{ tickers: string[] }>("/api/watchlist");
  const tickers = data?.tickers ?? [];
  const [quotes, setQuotes] = useState<Record<string, PriceEntry>>({});
  const key = tickers.join(",");

  useEffect(() => {
    if (!key) return;
    const load = () => prices(key.split(",")).then(setQuotes).catch(() => {});
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, [key]);

  const remove = (t: string) => api(`/api/watchlist/${t}`, token, undefined, "DELETE").then(reload);

  return (
    <Shell>
      <div className="mb-4"><Search onPick={(t) => router.push(`/stock/${t}`)} /></div>
      {error && <p className="down mb-3 text-sm">{error}</p>}
      <div className="card">
        <table className="w-full">
          <thead><tr><th>Ticker</th><th className="text-right">Price</th><th /></tr></thead>
          <tbody>
            {tickers.map((t) => (
              <tr key={t}>
                <td><Link href={`/stock/${t}`} className="font-semibold">{t}</Link></td>
                <td className="text-right">{quotes[t]?.error ? <span className="down text-sm">{quotes[t].error}</span> : inr(quotes[t]?.price)}</td>
                <td className="text-right"><button className="muted" onClick={() => remove(t)}>✕</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        {data && !tickers.length && <p className="muted">Your watchlist is empty. Search for a stock and use ★ on its page.</p>}
      </div>
    </Shell>
  );
}
