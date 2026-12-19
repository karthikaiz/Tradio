"use client";

import { useEffect, useState } from "react";
import { api, SearchResult } from "@/lib/api";

/** Type-ahead over the backend's instrument search; `onPick` gets the chosen ticker. */
export default function Search({ onPick }: { onPick: (ticker: string) => void }) {
  const [q, setQ] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);

  useEffect(() => {
    if (q.trim().length < 2) return;
    const id = setTimeout(() => {
      api<{ results: SearchResult[] }>(`/api/market/search?q=${encodeURIComponent(q.trim())}`)
        .then((r) => setResults(r.results)).catch(() => setResults([]));
    }, 300);
    return () => clearTimeout(id);
  }, [q]);

  const shown = q.trim().length < 2 ? [] : results;
  return (
    <div className="relative">
      <input className="input" placeholder="Search stocks (e.g. RELIANCE)" value={q} onChange={(e) => setQ(e.target.value)} />
      {shown.length > 0 && (
        <ul className="card absolute z-10 mt-1 w-full p-1">
          {shown.slice(0, 8).map((r) => (
            <li key={r.ticker}>
              <button className="flex w-full justify-between rounded p-2 text-left hover:bg-white/5"
                onClick={() => { onPick(r.ticker); setQ(""); }}>
                <span>{r.ticker}</span><span className="muted truncate pl-3 text-sm">{r.name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
