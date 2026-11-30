"use client";

import { usePathname } from "next/navigation";
import { useShallow } from "zustand/react/shallow";
import { Badge, Dot } from "@/components/ui/Badge";
import { C } from "@/lib/colors";
import { simTimeLabel } from "@/lib/format";
import type { ConnectionState } from "@/lib/types";
import { useTwinStore } from "@/store/twinStore";
import { GuideButton } from "@/components/guide/Guide";
import { pageHint, pageTitle } from "./Rail";

const CONN: Record<ConnectionState, { color: string; label: string; pulse?: boolean }> = {
  idle: { color: C.dim, label: "idle" },
  connecting: { color: C.warn, label: "connecting", pulse: true },
  open: { color: C.good, label: "live" },
  reconnecting: { color: C.warn, label: "reconnecting", pulse: true },
  closed: { color: C.bad, label: "offline" },
  mock: { color: C.violet, label: "mock" },
};

export function TopBar() {
  const pathname = usePathname();
  const { connection, simTime, tick, status } = useTwinStore(
    useShallow((s) => ({ connection: s.connection, simTime: s.simTime, tick: s.tick, status: s.status })),
  );
  const conn = CONN[connection];
  return (
    <header className="col-span-2 flex items-center gap-4 border-b border-border bg-panel px-3">
      <div className="flex items-center gap-2">
        <span className="inline-block h-2.5 w-2.5 rounded-sm bg-accent shadow-[0_0_10px_#22d3ee]" />
        <span className="text-sm font-bold tracking-[0.22em] text-text">NEXUS</span>
        <span className="hidden text-[10px] uppercase tracking-widest text-dim 2xl:inline">Digital twin · autonomous ops</span>
      </div>
      <span className="text-dim">/</span>
      <span className="shrink-0 text-xs font-semibold text-text">{pageTitle(pathname)}</span>
      <span className="hidden min-w-0 truncate text-[11px] text-muted md:inline">{pageHint(pathname)}</span>

      <div className="ml-auto flex shrink-0 items-center gap-3">
        <GuideButton />
        <div className="flex items-center gap-2 rounded border border-border bg-bg px-2 py-1">
          <span className="label">Sim</span>
          <span className="num text-xs text-text">{simTimeLabel(simTime)}</span>
          <span className="num text-[10px] text-dim">t={tick}</span>
          {status && (
            <span className={`num text-[10px] ${status.running ? "text-good" : "text-warn"}`}>
              {status.running ? `▶ ${status.ticks_per_second}×` : "❚❚ paused"}
            </span>
          )}
        </div>
        <div className="hidden items-center gap-1.5 xl:flex">
          {status && (
            <>
              <Badge color={C.muted} title="Warehouse size: small is 12 robots and about 400 orders an hour">
                {status.scale}
              </Badge>
              <Badge color={C.accent} title="How work is dispatched right now. baseline: first come, first served. optimized: CP-SAT assignment, batching and congestion-aware routing.">
                {status.strategy}
              </Badge>
              <Badge color={C.muted} mono>
                seed {status.seed}
              </Badge>
              {status.autopilot && <Badge color={C.violet}>autopilot</Badge>}
              <Badge
                color={status.llm.available ? C.violet : C.dim}
                title={
                  status.llm.available
                    ? `Plans are proposed by ${status.llm.model}, then validated, simulated and risk-checked`
                    : "No language model on this server. Plans come from deterministic playbooks and are still validated, simulated and risk-checked."
                }
              >
                LLM {status.llm.available ? "on" : "off"}
              </Badge>
            </>
          )}
        </div>
        <div className="flex items-center gap-1.5" title={`WebSocket: ${conn.label}`}>
          <Dot color={conn.color} pulse={conn.pulse} />
          <span className="text-[10px] uppercase tracking-wider text-muted">{conn.label}</span>
        </div>
      </div>
    </header>
  );
}
