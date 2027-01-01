"use client";

import { useEffect, useState } from "react";

export interface StreamPrice {
  ticker: string;
  price: number;
  change_pct: number;
}

const POLL_MS = 5000;

// Live prices for a list of tickers, refreshed every 5 s from /api/market/quotes (the backend no longer streams).
export function usePriceStream(tickers: string[]): Record<string, StreamPrice> {
  const [prices, setPrices] = useState<Record<string, StreamPrice>>({});
  // Stable string key so the effect only re-runs when the ticker list actually changes
  const tickersKey = [...tickers].sort().join(",");

  useEffect(() => {
    if (!tickersKey) return;
    const ctrl = new AbortController();
    const load = async () => {
      try {
        const res = await fetch(`/api/market/quotes?tickers=${encodeURIComponent(tickersKey)}`, { signal: ctrl.signal });
        if (res.ok) {
          const data = (await res.json()) as { prices: Record<string, StreamPrice> };
          setPrices((prev) => ({ ...prev, ...data.prices }));
        }
      } catch {
        // network blip or abort: keep the last prices, try again next tick
      }
    };
    load();
    const id = setInterval(load, POLL_MS);
    return () => {
      clearInterval(id);
      ctrl.abort();
    };
  }, [tickersKey]);

  return prices;
}
