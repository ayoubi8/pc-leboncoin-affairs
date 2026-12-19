import { Link } from "react-router-dom";
import { cn } from "../lib/utils";
import type { LiveRun, LiveStatus } from "../lib/api";
import { formatDuration, remaining, useLive, useTicker } from "../lib/useLive";

type Tone = "ok" | "run" | "bad" | "warn" | "idle";

const TONE_DOT: Record<Tone, string> = {
  ok: "bg-primary shadow-[0_0_8px_rgba(16,185,129,0.75)]",
  run: "bg-info-ink animate-pulse shadow-[0_0_8px_rgba(34,211,238,0.75)]",
  bad: "bg-danger-ink shadow-[0_0_8px_rgba(251,113,133,0.7)]",
  warn: "bg-warning-ink",
  idle: "bg-ink-faint",
};

export function Dot({ tone, className }: { tone: Tone; className?: string }) {
  return <span aria-hidden="true" className={cn("inline-block h-2 w-2 shrink-0 rounded-full", TONE_DOT[tone], className)} />;
}

export function ProgressBar({ pct, tone = "primary", label }: { pct: number; tone?: "primary" | "danger"; label?: string }) {
  return (
    <div
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(pct)}
      aria-label={label}
      className="h-1.5 w-full overflow-hidden rounded-full bg-surface-inset"
    >
      <div
        className={cn(
          "h-full rounded-full transition-[width] duration-700 ease-out",
          tone === "danger" ? "bg-danger-ink" : "bg-primary",
        )}
        style={{ width: `${Math.max(2, Math.min(100, pct))}%` }}
      />
    </div>
  );
}

/** One running scan: name, current stage and a bar. Used in the sidebar and on the Live page. */
export function RunningScan({ run, compact = false }: { run: LiveRun; compact?: boolean }) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2 text-xs">
        <span className="truncate font-medium text-ink">{run.search_name}</span>
        <span className="font-mono-num text-primary">{run.pct}%</span>
      </div>
      <ProgressBar pct={run.pct} label={`Scan progress: ${run.search_name}`} />
      <p className={cn("truncate text-ink-muted", compact ? "text-[11px]" : "text-xs")}>{run.stage_label}</p>
    </div>
  );
}

export function liveSummary(live: LiveStatus | undefined, offline: boolean): { tone: Tone; text: string } {
  if (offline) return { tone: "bad", text: "Radar offline" };
  if (!live) return { tone: "idle", text: "Connecting…" };
  if (live.running.length) return { tone: "run", text: `Scanning · ${live.running[0].pct}%` };
  if (!live.ok) return { tone: "bad", text: `${live.problems.length} issue${live.problems.length === 1 ? "" : "s"}` };
  return { tone: "ok", text: "RADAR LIVE" };
}

function formatClock(seconds: number | null): string {
  if (seconds === null || seconds < 0) return "--:--";
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  if (mins >= 60) {
    const hrs = Math.floor(mins / 60);
    return `${hrs}h ${String(mins % 60).padStart(2, "0")}m`;
  }
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

/** Desktop sidebar radar widget. */
export default function LivePanel() {
  const { live, updatedAt, offline } = useLive();
  const now = useTicker();
  const summary = liveSummary(live, offline);
  const nextIn = remaining(live?.next?.due_in_s, updatedAt, now);

  return (
    <Link
      to="/live"
      className="mt-4 block rounded-xl border border-border bg-surface-sunken p-3 transition-colors hover:border-border-strong hover:bg-surface-muted/80"
      aria-label="Open live activity"
    >
      {offline ? (
        <div className="space-y-1">
          <div className="flex items-center gap-2 text-xs font-semibold text-danger-ink">
            <Dot tone="bad" />
            Backend unreachable
          </div>
          <p className="text-[11px] text-ink-muted">Start the backend to resume live scans.</p>
        </div>
      ) : live?.running.length ? (
        <div className="space-y-2">
          <div className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-wider text-info-ink">
            <Dot tone="run" />
            Scanning live
          </div>
          {live.running.slice(0, 2).map((run) => (
            <RunningScan key={run.run_id} run={run} compact />
          ))}
        </div>
      ) : (
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-primary/25 bg-primary/10">
            <Dot tone={summary.tone} className={summary.tone === "ok" ? "animate-pulse" : ""} />
          </div>
          <div className="min-w-0 flex-1">
            <p className="text-[11px] text-ink-muted">
              {live?.auto_enabled && live.next ? "Next scan in" : live?.auto_enabled ? "Radar idle" : "Auto-scan off"}
            </p>
            <p className="font-mono-num text-sm font-semibold leading-tight text-ink">
              {live?.auto_enabled && live.next ? formatClock(nextIn) : live ? "Manual" : "…"}
            </p>
            {live?.next ? (
              <p className="mt-0.5 truncate text-[10px] text-ink-faint">{live.next.name}</p>
            ) : null}
          </div>
        </div>
      )}
    </Link>
  );
}

/** Slim status pill for the mobile header. */
export function LivePill() {
  const { live, offline } = useLive();
  const summary = liveSummary(live, offline);
  return (
    <Link
      to="/live"
      className="flex items-center gap-1.5 rounded-full border border-border bg-surface-sunken px-2.5 py-1 text-[10px] font-mono-num font-semibold text-ink-secondary"
    >
      <Dot tone={summary.tone} />
      {summary.text}
    </Link>
  );
}

/** Desktop top radar heartbeat strip pill. */
export function RadarPill() {
  const { live, offline } = useLive();
  const summary = liveSummary(live, offline);
  const lastRunAgo = live?.last_run?.finished_at
    ? (() => {
        const iso = live.last_run.finished_at;
        const ms = Date.now() - new Date(iso.endsWith("Z") ? iso : `${iso}Z`).getTime();
        const s = Math.max(0, Math.round(ms / 1000));
        return s < 60 ? `${s}s ago` : formatDuration(s);
      })()
    : null;

  return (
    <Link
      to="/live"
      className="flex items-center gap-2 rounded-full border border-border bg-surface-sunken px-3 py-1.5 text-xs transition-colors hover:border-border-strong"
    >
      <Dot tone={summary.tone} className={summary.tone === "ok" ? "animate-pulse" : ""} />
      <span
        className={cn(
          "font-mono-num text-[11px] font-semibold tracking-wide",
          summary.tone === "ok" ? "text-primary" : summary.tone === "bad" ? "text-danger-ink" : summary.tone === "run" ? "text-info-ink" : "text-ink-muted",
        )}
      >
        {summary.text}
      </span>
      {lastRunAgo ? <span className="text-[11px] text-ink-muted">· Last scan {lastRunAgo}</span> : null}
    </Link>
  );
}
