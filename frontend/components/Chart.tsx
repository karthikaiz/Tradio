"use client";

import { useEffect, useRef, useState } from "react";
import { AreaSeries, createChart, ISeriesApi, Time } from "lightweight-charts";
import { api, Candle } from "@/lib/api";

const PERIODS = ["1d", "5d", "1mo", "3mo", "1y"];

/** Closing-price area chart from /api/market/history, refreshed every 15 s. */
export default function Chart({ ticker }: { ticker: string }) {
  const box = useRef<HTMLDivElement>(null);
  const series = useRef<ISeriesApi<"Area"> | null>(null);
  const [period, setPeriod] = useState("1d");
  const [error, setError] = useState("");

  useEffect(() => {
    const chart = createChart(box.current!, {
      autoSize: true,
      layout: { background: { color: "#1E1E28" }, textColor: "#8890A8" },
      grid: { vertLines: { color: "rgba(255,255,255,0.04)" }, horzLines: { color: "transparent" } },
      timeScale: { timeVisible: true, borderColor: "#2A2A3A" },
    });
    series.current = chart.addSeries(AreaSeries, {
      lineColor: "#00C087", topColor: "rgba(0,192,135,0.2)", bottomColor: "rgba(0,192,135,0)",
    });
    return () => { chart.remove(); series.current = null; };
  }, []);

  useEffect(() => {
    const load = () =>
      api<{ candles: Candle[] }>(`/api/market/history?ticker=${ticker}&period=${period}`)
        .then((r) => {
          series.current?.setData(r.candles.map((c) => ({ time: c.time as Time, value: c.close })));
          setError("");
        })
        .catch((e) => setError(e.message));
    load();
    const id = setInterval(load, 15000);
    return () => clearInterval(id);
  }, [ticker, period]);

  return (
    <div className="card p-2">
      <div className="mb-2 flex gap-1">
        {PERIODS.map((p) => (
          <button key={p} onClick={() => setPeriod(p)} className="rounded px-2 py-1 text-xs"
            style={{ background: p === period ? "var(--accent)" : "transparent", color: p === period ? "var(--bg)" : "var(--muted)" }}>
            {p}
          </button>
        ))}
        {error && <span className="down ml-2 text-xs">{error}</span>}
      </div>
      <div ref={box} style={{ height: 320 }} />
    </div>
  );
}
