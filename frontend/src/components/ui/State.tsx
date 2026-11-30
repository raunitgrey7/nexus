"use client";

import { useEffect, useState, type ReactNode } from "react";
import { AlertTriangle, Inbox, RefreshCw } from "lucide-react";
import { Button } from "./Button";

export function Empty({ icon, title, hint, action }: { icon?: ReactNode; title: string; hint?: string; action?: ReactNode }) {
  return (
    <div className="flex h-full min-h-[120px] flex-col items-center justify-center gap-2 p-6 text-center">
      <div className="text-dim">{icon ?? <Inbox size={22} />}</div>
      <div className="text-xs text-muted">{title}</div>
      {hint && <div className="max-w-sm text-[11px] text-dim">{hint}</div>}
      {action}
    </div>
  );
}

export function Skeleton({ lines = 4, className = "" }: { lines?: number; className?: string }) {
  return (
    <div className={`flex flex-col gap-2 p-3 ${className}`} aria-busy="true">
      {Array.from({ length: lines }).map((_, i) => (
        <div
          key={i}
          className="h-3 animate-pulse rounded bg-panel-2"
          style={{ width: `${70 + ((i * 37) % 30)}%`, animationDelay: `${i * 80}ms` }}
        />
      ))}
    </div>
  );
}

export function ErrorBanner({ message, onRetry, className = "" }: { message: string; onRetry?: () => void; className?: string }) {
  return (
    <div className={`flex items-center gap-2 rounded border border-bad/40 bg-bad/10 px-3 py-2 text-xs text-bad ${className}`}>
      <AlertTriangle size={14} className="shrink-0" />
      <span className="min-w-0 flex-1 truncate" title={message}>
        {message}
      </span>
      {onRetry && (
        <Button size="xs" variant="danger" icon={<RefreshCw size={11} />} onClick={onRetry}>
          Retry
        </Button>
      )}
    </div>
  );
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="flex h-full min-h-[120px] items-center justify-center gap-2 text-xs text-muted">
      <span className="h-2 w-2 animate-ping rounded-full bg-accent" />
      {label}…
    </div>
  );
}

/**
 * A loading state that tells the truth about a slow first response: the public demo API runs on a
 * free tier that sleeps when idle, so the first request can take most of a minute.
 */
/** Seconds since mount, for waits that are long enough to deserve a clock. */
export function Elapsed({ className = "" }: { className?: string }) {
  const [s, setS] = useState(0);
  useEffect(() => {
    const t0 = Date.now();
    const iv = setInterval(() => setS(Math.round((Date.now() - t0) / 1000)), 1000);
    return () => clearInterval(iv);
  }, []);
  return <span className={`num ${className}`}>{s} s</span>;
}

export function WakingServer({ label = "Loading" }: { label?: string }) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setSlow(true), 5000);
    return () => clearTimeout(t);
  }, []);
  return (
    <div className="flex h-full min-h-[120px] flex-col items-center justify-center gap-2 text-center">
      <div className="flex items-center gap-2 text-xs text-muted">
        <span className="h-2 w-2 animate-ping rounded-full bg-accent" />
        {label}…
      </div>
      {slow && (
        <p className="fade-in max-w-xs text-[11px] leading-relaxed text-dim">
          The demo server sleeps when nobody is using it. Waking it takes up to a minute, then everything is live.
        </p>
      )}
    </div>
  );
}
