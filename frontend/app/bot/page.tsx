"use client";

import Shell from "@/components/Shell";
import { inr } from "@/lib/api";
import { useApi } from "@/lib/use-api";

interface Status { status: string; climate_score: number | null; climate_regime: string | null; circuit_breaker: string; last_heartbeat: string | null; daily_pnl: number | null; open_positions_count: number }
interface Position { id: number; ticker: string; entry_price: number; current_price: number | null; stop_loss: number | null; target_1: number | null; quantity: number; pnl: number | null; strategy: string; thesis: string | null }
interface Scan { id: number; ticker: string; tier: string | null; action: string; skip_reason: string | null; llm_thesis: string | null }
interface Log { id: number; timestamp: string; level: string; message: string }

const LEVEL = { ERROR: "down", WARNING: "down", TRADE: "up" } as Record<string, string>;
const ago = (iso: string | null) => (iso ? `${Math.round((Date.now() - new Date(iso).getTime()) / 60000)} min ago` : "never");

/** Read-only view of the tables AlgoBot writes (bot_status, bot_positions, bot_scan_results, bot_logs). */
export default function BotPage() {
  const { data: s, error } = useApi<Status>("/api/bot/status", 30000);
  const { data: positions } = useApi<Position[]>("/api/bot/positions", 30000);
  const { data: scans } = useApi<Scan[]>("/api/bot/scan-results", 30000);
  const { data: logs } = useApi<Log[]>("/api/bot/logs?limit=50", 30000);
  return (
    <Shell>
      {error && <p className="down mb-3 text-sm">{error}</p>}
      {s && (
        <div className="card mb-4 flex flex-wrap gap-x-6 gap-y-1 font-mono text-sm">
          <b className={s.status === "RUNNING" ? "up" : "muted"}>{s.status}</b>
          <span>Climate {s.climate_score ?? "—"} {s.climate_regime}</span>
          <span className={s.circuit_breaker === "OK" ? "" : "down"}>Circuit {s.circuit_breaker}</span>
          <span>Day P&L {inr(s.daily_pnl, 0)}</span>
          <span>{s.open_positions_count} positions</span>
          <span className="muted">heartbeat {ago(s.last_heartbeat)}</span>
        </div>
      )}
      <h2 className="muted mb-2 text-sm">Open positions</h2>
      <div className="card mb-4 overflow-x-auto">
        <table className="w-full">
          <thead><tr><th>Ticker</th><th>Qty</th><th>Entry</th><th>Now</th><th>Stop</th><th>Target</th><th>P&L</th><th>Strategy</th></tr></thead>
          <tbody>
            {positions?.map((p) => (
              <tr key={p.id} title={p.thesis ?? ""}>
                <td className="font-semibold">{p.ticker}</td><td>{p.quantity}</td><td>{inr(p.entry_price)}</td>
                <td>{inr(p.current_price)}</td><td>{inr(p.stop_loss)}</td><td>{inr(p.target_1)}</td>
                <td className={(p.pnl ?? 0) >= 0 ? "up" : "down"}>{inr(p.pnl, 0)}</td><td className="muted">{p.strategy}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h2 className="muted mb-2 text-sm">Today&apos;s scan ({scans?.length ?? 0})</h2>
      <div className="card mb-4 overflow-x-auto">
        <table className="w-full">
          <thead><tr><th>Ticker</th><th>Tier</th><th>Action</th><th>Why</th></tr></thead>
          <tbody>
            {scans?.map((r) => (
              <tr key={r.id}>
                <td className="font-semibold">{r.ticker}</td><td>{r.tier ?? "—"}</td>
                <td className={r.action === "BOUGHT" ? "up" : "muted"}>{r.action}</td>
                <td className="muted text-sm">{r.skip_reason ?? r.llm_thesis ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h2 className="muted mb-2 text-sm">Log</h2>
      <div className="card font-mono text-xs">
        {logs?.map((l) => (
          <div key={l.id}>
            <span className="muted">{new Date(l.timestamp).toLocaleTimeString("en-IN", { hour12: false })}</span>{" "}
            <span className={LEVEL[l.level]}>{l.level}</span> {l.message}
          </div>
        ))}
      </div>
    </Shell>
  );
}
