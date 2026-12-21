import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ExternalLink, FlaskConical, RefreshCw } from "lucide-react";
import { api, type ExperimentCategory, type ExperimentDeal } from "../lib/api";
import { cn } from "../lib/utils";
import { Button } from "../components/ui";

const STATUS_STYLE: Record<string, string> = {
  baseline: "border-border bg-surface-muted text-ink-secondary",
  active: "border-primary/30 bg-primary/10 text-primary",
  kept: "border-success-border bg-success-bg text-success-ink",
  dropped: "border-danger-border bg-danger-bg text-danger-ink",
};

const CONF_STYLE: Record<string, string> = {
  high: "bg-success-bg text-success-ink",
  medium: "bg-warning-bg text-warning-ink",
  low: "bg-danger-bg text-danger-ink",
  existing: "bg-surface-muted text-ink-muted",
  none: "bg-surface-muted text-ink-muted",
};

function fmtDzd(val: number | null | undefined): string {
  if (val == null || Number.isNaN(val)) return "—";
  return `${Math.round(val).toLocaleString("en-US")} DA`;
}

function fmtEur(val: number | null | undefined): string {
  if (val == null || Number.isNaN(val)) return "—";
  return `${val.toFixed(0)} €`;
}

function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "Never";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

export default function Experiment() {
  const [selectedDay, setSelectedDay] = useState<number | null>(null);

  const {
    data: state,
    isLoading,
    isError,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: ["experiment-state"],
    queryFn: api.experiment.state,
    staleTime: 30_000,
  });

  const { data: selectedRun } = useQuery({
    queryKey: ["experiment-run", selectedDay],
    queryFn: () => api.experiment.run(selectedDay as number),
    enabled: selectedDay !== null && selectedDay >= 1,
    staleTime: 60_000,
  });

  const categories: ExperimentCategory[] = state?.categories ?? [];
  const deals: ExperimentDeal[] = selectedDay && selectedRun ? selectedRun.deals : (state?.latest_deals ?? []);
  const dzResearch = state?.dz_research ?? [];
  const decisionLog = [...(state?.decision_log ?? [])].reverse();

  const dzOkCount = dzResearch.filter((r) => r.status === "ok").length;
  const dzMissCount = dzResearch.filter((r) => r.status !== "ok").length;
  const keptCount = categories.filter((c) => c.status === "kept").length;
  const droppedCount = categories.filter((c) => c.status === "dropped").length;
  const activeCount = categories.filter((c) => c.status === "active").length;
  const baselineCount = categories.filter((c) => c.status === "baseline").length;
  const missingPriceCount = selectedDay && selectedRun ? selectedRun.missing_price_count : (state?.missing_price_count ?? 0);

  const availableDays = Array.from({ length: state?.current_day ?? 0 }, (_, i) => i + 1);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight text-ink">
            <FlaskConical className="h-6 w-6 text-primary" />
            7-Day Profitability Experiment
          </h1>
          <p className="mt-1 text-sm text-ink-muted">
            Read-only tracker · Fixed formula: buy + 40€ shipping + 15€ fees vs DZ median / 280 DA (estimate, never verified).
          </p>
        </div>
        <div className="flex items-center gap-2">
          {availableDays.length > 0 && (
            <select
              value={selectedDay ?? ""}
              onChange={(e) => setSelectedDay(e.target.value ? Number(e.target.value) : null)}
              className="rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-ink"
              aria-label="Select experiment day"
            >
              <option value="">Latest (Day {state?.current_day ?? 0})</option>
              {availableDays.map((d) => (
                <option key={d} value={d}>
                  Day {d}
                </option>
              ))}
            </select>
          )}
          <Button variant="secondary" size="sm" onClick={() => refetch()} disabled={isFetching}>
            <RefreshCw className={cn("h-3.5 w-3.5", isFetching && "animate-spin")} />
            Refresh
          </Button>
        </div>
      </div>

      {isLoading ? (
        <div className="rounded-xl border border-border bg-surface p-8 text-center text-sm text-ink-muted">
          Loading experiment state…
        </div>
      ) : isError ? (
        <div className="rounded-xl border border-danger-border bg-danger-bg p-6 text-sm text-danger-ink">
          Failed to load experiment state from <code>/api/experiment/state</code>.
        </div>
      ) : (
        <>
          {/* KPI strip */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <div className="rounded-xl border border-border bg-surface p-4">
              <p className="text-[11px] font-medium uppercase tracking-wider text-ink-muted">Day</p>
              <p className="font-mono-num mt-1 text-2xl font-bold text-ink">
                {state?.current_day ?? 0}/{state?.max_days ?? 7}
              </p>
              <p className="mt-0.5 text-[11px] capitalize text-ink-muted">{state?.status ?? "not_started"}</p>
            </div>
            <div className="rounded-xl border border-border bg-surface p-4">
              <p className="text-[11px] font-medium uppercase tracking-wider text-ink-muted">Last Run</p>
              <p className="mt-1 text-sm font-semibold text-ink">{fmtTime(state?.last_run_at)}</p>
              <p className="mt-0.5 text-[11px] text-ink-muted">{state?.last_run_date ?? "—"}</p>
            </div>
            <div className="rounded-xl border border-border bg-surface p-4">
              <p className="text-[11px] font-medium uppercase tracking-wider text-ink-muted">Categories</p>
              <p className="font-mono-num mt-1 text-xl font-bold text-ink">{categories.length}</p>
              <p className="mt-0.5 text-[11px] text-ink-muted">
                {baselineCount} base · {activeCount} act · {keptCount} kept · {droppedCount} drop
              </p>
            </div>
            <div className="rounded-xl border border-border bg-surface p-4">
              <p className="text-[11px] font-medium uppercase tracking-wider text-ink-muted">Profitable Deals</p>
              <p className="font-mono-num mt-1 text-2xl font-bold text-success-ink">{deals.length}</p>
              <p className="mt-0.5 text-[11px] text-ink-muted">
                {deals.filter((d) => d.robust).length} robust (both ≥ 15%)
              </p>
            </div>
            <div className="rounded-xl border border-border bg-surface p-4">
              <p className="text-[11px] font-medium uppercase tracking-wider text-ink-muted">Missing DZ Price</p>
              <p className="font-mono-num mt-1 text-2xl font-bold text-warning-ink">{missingPriceCount}</p>
              <p className="mt-0.5 text-[11px] text-ink-muted">Excluded, never guessed</p>
            </div>
            <div className="rounded-xl border border-border bg-surface p-4">
              <p className="text-[11px] font-medium uppercase tracking-wider text-ink-muted">DZ Coverage</p>
              <p className="font-mono-num mt-1 text-xl font-bold text-ink">
                {dzOkCount}/{dzOkCount + dzMissCount}
              </p>
              <p className="mt-0.5 text-[11px] text-ink-muted">{dzMissCount} insufficient (n &lt; 5)</p>
            </div>
          </div>

          {/* Selected day 5-line summary */}
          {selectedRun?.summary_lines && selectedRun.summary_lines.length > 0 && (
            <section className="rounded-xl border border-border bg-surface p-4">
              <h2 className="mb-2 text-sm font-semibold text-ink">Day {selectedRun.day} Summary</h2>
              <div className="space-y-1 font-mono text-xs text-ink-secondary">
                {selectedRun.summary_lines.map((line, i) => (
                  <p key={i}>{line}</p>
                ))}
              </div>
            </section>
          )}

          {/* Profitable Deals table */}
          <section className="rounded-xl border border-border bg-surface">
            <div className="flex items-center justify-between border-b border-border px-4 py-3">
              <h2 className="text-sm font-semibold text-ink">
                Profitable Deals {selectedDay ? `(Day ${selectedDay})` : "(Latest Run)"}
              </h2>
              <span className="text-xs text-ink-muted">{deals.length} deals ≥ 15%</span>
            </div>
            {deals.length === 0 ? (
              <p className="p-6 text-center text-sm text-ink-muted">
                No profitable deals recorded yet. Run <code>run_daily.py</code> to evaluate listings.
              </p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border bg-surface-muted/40 text-[11px] uppercase tracking-wider text-ink-muted">
                    <tr>
                      <th className="px-4 py-2.5">Model / Listing</th>
                      <th className="px-3 py-2.5">Buy EUR</th>
                      <th className="px-3 py-2.5">DZ Median</th>
                      <th className="px-3 py-2.5">p25–p75</th>
                      <th className="px-3 py-2.5">Conf.</th>
                      <th className="px-3 py-2.5">Margin</th>
                      <th className="px-3 py-2.5">Conserv. (0.9×)</th>
                      <th className="px-3 py-2.5">Age (h)</th>
                      <th className="px-3 py-2.5 text-right">Link</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {deals.map((d, idx) => (
                      <tr key={`${d.listing_id ?? idx}-${d.category_id}`} className="hover:bg-surface-muted/30">
                        <td className="max-w-xs px-4 py-2.5">
                          <div className="font-semibold text-ink">{d.model}</div>
                          <div className="truncate text-[11px] text-ink-muted">{d.subject}</div>
                        </td>
                        <td className="font-mono-num px-3 py-2.5 text-ink">{fmtEur(d.buy_eur)}</td>
                        <td className="font-mono-num px-3 py-2.5 text-ink">{fmtDzd(d.dz_median_dzd)}</td>
                        <td className="font-mono-num px-3 py-2.5 text-ink-muted">
                          {d.dz_p25_dzd && d.dz_p75_dzd
                            ? `${Math.round(d.dz_p25_dzd / 1000)}k–${Math.round(d.dz_p75_dzd / 1000)}k`
                            : "—"}
                        </td>
                        <td className="px-3 py-2.5">
                          <span className={cn("rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase", CONF_STYLE[d.confidence] || CONF_STYLE.none)}>
                            {d.confidence}
                          </span>
                        </td>
                        <td className="font-mono-num px-3 py-2.5 font-semibold text-success-ink">
                          {d.margin_pct.toFixed(1)}%
                        </td>
                        <td
                          className={cn(
                            "font-mono-num px-3 py-2.5 font-semibold",
                            d.robust ? "text-success-ink" : "text-warning-ink",
                          )}
                        >
                          {d.conservative_margin_pct.toFixed(1)}%
                        </td>
                        <td className="font-mono-num px-3 py-2.5 text-ink-muted">
                          {d.listed_hours != null ? `${d.listed_hours.toFixed(0)}h` : "—"}
                        </td>
                        <td className="px-3 py-2.5 text-right">
                          {d.url ? (
                            <a
                              href={d.url}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 text-primary hover:underline"
                            >
                              Ad <ExternalLink className="h-3 w-3" />
                            </a>
                          ) : (
                            "—"
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Categories table */}
          <section className="rounded-xl border border-border bg-surface">
            <div className="border-b border-border px-4 py-3">
              <h2 className="text-sm font-semibold text-ink">Categories (Baseline &amp; Experiment)</h2>
            </div>
            {categories.length === 0 ? (
              <p className="p-6 text-center text-sm text-ink-muted">No categories tracked yet.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border bg-surface-muted/40 text-[11px] uppercase tracking-wider text-ink-muted">
                    <tr>
                      <th className="px-4 py-2.5">Category</th>
                      <th className="px-3 py-2.5">Status</th>
                      <th className="px-3 py-2.5">Kind</th>
                      <th className="px-3 py-2.5">Max EUR</th>
                      <th className="px-3 py-2.5">Days</th>
                      <th className="px-3 py-2.5">Robust</th>
                      <th className="px-3 py-2.5">Missing DZ</th>
                      <th className="px-3 py-2.5">Avg Age</th>
                      <th className="px-4 py-2.5">Reason / Note</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {categories.map((c) => (
                      <tr key={c.id} className="hover:bg-surface-muted/30">
                        <td className="px-4 py-2.5 font-medium text-ink">
                          {c.name}
                          <div className="text-[11px] text-ink-muted">{c.keywords}</div>
                        </td>
                        <td className="px-3 py-2.5">
                          <span className={cn("rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase", STATUS_STYLE[c.status] || STATUS_STYLE.baseline)}>
                            {c.status}
                          </span>
                        </td>
                        <td className="px-3 py-2.5 uppercase text-ink-muted">{c.kind}</td>
                        <td className="font-mono-num px-3 py-2.5 text-ink">{fmtEur(c.price_max_eur)}</td>
                        <td className="font-mono-num px-3 py-2.5 text-ink">{c.days_checked}</td>
                        <td className="font-mono-num px-3 py-2.5 text-ink">{c.robust_count}</td>
                        <td className="font-mono-num px-3 py-2.5 text-warning-ink">{c.missing_price_count}</td>
                        <td className="font-mono-num px-3 py-2.5 text-ink-muted">
                          {c.avg_longevity_hours != null ? `${c.avg_longevity_hours.toFixed(0)}h` : "—"}
                        </td>
                        <td className="max-w-xs px-4 py-2.5 text-[11px] text-ink-muted">
                          {c.drop_reason || "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Decision log */}
          <section className="rounded-xl border border-border bg-surface">
            <div className="border-b border-border px-4 py-3">
              <h2 className="text-sm font-semibold text-ink">Decision Log ({decisionLog.length})</h2>
            </div>
            {decisionLog.length === 0 ? (
              <p className="p-6 text-center text-sm text-ink-muted">No decisions recorded yet.</p>
            ) : (
              <div className="divide-y divide-border">
                {decisionLog.slice(0, 50).map((entry, idx) => (
                  <div key={idx} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-4 py-2.5 text-xs">
                    <span className="font-mono-num rounded bg-surface-muted px-1.5 py-0.5 text-[10px] font-semibold text-ink-secondary">
                      D{entry.day}
                    </span>
                    <span className="font-mono text-[11px] font-semibold uppercase text-primary">{entry.action}</span>
                    <span className="font-medium text-ink">{entry.category_id}</span>
                    <span className="flex-1 text-ink-muted">{entry.reason}</span>
                    <span className="text-[10px] text-ink-muted">{fmtTime(entry.timestamp)}</span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
