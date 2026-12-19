import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  BellRing,
  Clock,
  Flame,
  Kanban,
  TrendingUp,
} from "lucide-react";
import { api } from "../lib/api";
import { cn, dateShort, dzd, eur, timeAgo } from "../lib/utils";
import { Badge, Button, Card, CardHeader, EmptyState, Skeleton } from "../components/ui";
import ListingCard from "../components/ListingCard";
import SetupChecklist from "../components/SetupChecklist";
import { formatDuration, remaining, useLive, useTicker } from "../lib/useLive";

type FeedTab = "all" | "24h" | "favorites" | "great";

const FEED_TABS: { id: FeedTab; label: string }[] = [
  { id: "all", label: "All Fresh" },
  { id: "24h", label: "Under 24h" },
  { id: "favorites", label: "Favorites" },
  { id: "great", label: "Great Only" },
];

function KpiCard({
  label,
  value,
  hint,
  icon: Icon,
  tone = "default",
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
  icon: React.ComponentType<{ className?: string }>;
  tone?: "default" | "emerald" | "amber";
}) {
  return (
    <Card className="p-4 transition-colors hover:border-border-strong">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs font-medium text-ink-muted">{label}</p>
        <Icon
          className={cn(
            "h-4 w-4 shrink-0",
            tone === "emerald"
              ? "text-primary"
              : tone === "amber"
                ? "text-warning-ink"
                : "text-ink-faint",
          )}
        />
      </div>
      <div
        className={cn(
          "font-mono-num mt-2 text-2xl font-bold leading-none tracking-tight",
          tone === "emerald"
            ? "text-success-ink"
            : tone === "amber"
              ? "text-warning-ink"
              : "text-ink",
        )}
      >
        {value}
      </div>
      {hint ? <p className="mt-2 truncate text-[11px] text-ink-muted">{hint}</p> : null}
    </Card>
  );
}

function HealthBanner() {
  const { data } = useQuery({ queryKey: ["health"], queryFn: api.ops.health, refetchInterval: 60_000 });
  if (!data || (data.ok && !data.problems.length)) return null;

  return (
    <div className="space-y-1.5 rounded-xl border border-danger-border bg-danger-bg px-4 py-3 text-xs text-danger-ink">
      {data.problems.map((problem) => (
        <p key={problem.kind} className="flex items-start gap-2">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{problem.message}</span>
        </p>
      ))}
      {data.problems.some((p) => p.kind.startsWith("key_")) ? (
        <p className="pl-6">
          <Link to="/settings" className="font-semibold underline">
            Open Settings and press “Test key”
          </Link>
        </p>
      ) : null}
    </div>
  );
}

export default function Dashboard() {
  const [tab, setTab] = useState<FeedTab>("all");
  const { live, updatedAt } = useLive();
  const now = useTicker();
  const nextIn = remaining(live?.next?.due_in_s, updatedAt, now);

  const dashboardQuery = useQuery({
    queryKey: ["dashboard"],
    queryFn: api.dashboard,
    refetchInterval: 30_000,
  });
  const actNowQuery = useQuery({
    queryKey: ["actNow"],
    queryFn: () => api.ops.actNow(18),
    refetchInterval: 30_000,
  });
  const pipelineQuery = useQuery({
    queryKey: ["pipeline"],
    queryFn: api.ops.pipeline,
    refetchInterval: 60_000,
  });
  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: api.settings.get,
    staleTime: 60_000,
  });

  const fxRate = settingsQuery.data?.eur_dzd_parallel ?? 280;
  const freshItems = actNowQuery.data?.items ?? [];

  const avgProfitEur = useMemo(() => {
    const profits = freshItems
      .map((i) => i.profit_ask_eur ?? i.ai_profit_eur)
      .filter((v): v is number => v !== null && v !== undefined);
    if (!profits.length) return null;
    return Math.round(profits.reduce((sum, p) => sum + p, 0) / profits.length);
  }, [freshItems]);

  const under1hCount = useMemo(
    () => freshItems.filter((i) => i.age_hours !== null && i.age_hours !== undefined && i.age_hours <= 1).length,
    [freshItems],
  );
  const under6hCount = useMemo(
    () => freshItems.filter((i) => i.age_hours !== null && i.age_hours !== undefined && i.age_hours <= 6).length,
    [freshItems],
  );

  const filteredItems = useMemo(() => {
    if (tab === "24h") {
      return freshItems.filter((i) => i.age_hours !== null && i.age_hours !== undefined && i.age_hours <= 24);
    }
    if (tab === "favorites") {
      return freshItems.filter((i) => Boolean(i.is_favorite));
    }
    if (tab === "great") {
      return freshItems.filter((i) => i.ai_verdict_label === "great" || i.deal_label === "excellent");
    }
    return freshItems;
  }, [freshItems, tab]);

  if (dashboardQuery.isLoading && actNowQuery.isLoading) {
    return (
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-24" />
          ))}
        </div>
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-80" />
          ))}
        </div>
      </div>
    );
  }

  if (dashboardQuery.isError || !dashboardQuery.data) {
    return (
      <EmptyState
        title="Could not load the Sniper Feed"
        description={
          dashboardQuery.error instanceof Error
            ? dashboardQuery.error.message
            : "Is the backend running on port 8000?"
        }
        action={<Button onClick={() => window.location.reload()}>Retry</Button>}
      />
    );
  }

  const { kpis, recent_runs, alerts, best_deals } = dashboardQuery.data;
  const activePipelineCount = pipelineQuery.data
    ? pipelineQuery.data.rows.filter((r) => ["contacted", "bought", "shipped"].includes(r.pipeline_status)).length
    : 0;
  const realisedProfit = pipelineQuery.data?.realised_profit_eur ?? 0;

  return (
    <div className="space-y-5">
      <HealthBanner />
      <SetupChecklist />

      {/* 4 Operational KPI Cards */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Fresh Opportunities"
          value={freshItems.length}
          icon={Flame}
          hint={
            actNowQuery.data?.unpriced_fresh
              ? `${actNowQuery.data.unpriced_fresh} fresh ads waiting for DZ price`
              : `${kpis.new_today} new today · ${kpis.active_searches} active searches`
          }
        />
        <KpiCard
          label="Avg Profit"
          value={avgProfitEur !== null ? `${avgProfitEur >= 0 ? "+" : "−"}${eur(Math.abs(avgProfitEur))}` : "—"}
          icon={TrendingUp}
          tone={avgProfitEur !== null && avgProfitEur > 0 ? "emerald" : "default"}
          hint={avgProfitEur !== null ? `${avgProfitEur >= 0 ? "+" : ""}${dzd(avgProfitEur * fxRate)} avg` : "awaiting priced deals"}
        />
        <KpiCard
          label={under1hCount > 0 ? "Under 1 Hour" : "Under 6 Hours"}
          value={under1hCount > 0 ? under1hCount : under6hCount}
          icon={Clock}
          tone={under1hCount > 0 || under6hCount > 0 ? "amber" : "default"}
          hint={under1hCount > 0 ? "Fast response required" : "Fresh window opportunities"}
        />
        <KpiCard
          label="Active Pipeline"
          value={
            <span className="inline-flex items-baseline gap-2">
              <span>{activePipelineCount}</span>
              {realisedProfit !== 0 ? (
                <span className={cn("text-sm font-semibold", realisedProfit > 0 ? "text-success-ink" : "text-danger-ink")}>
                  {realisedProfit > 0 ? "+" : "−"}
                  {eur(Math.abs(realisedProfit))}
                </span>
              ) : null}
            </span>
          }
          icon={Kanban}
          hint={`${pipelineQuery.data?.sold ?? 0} sold · ${kpis.total_listings} indexed`}
        />
      </div>

      {/* Hero Sniper Feed */}
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-lg font-bold tracking-tight text-ink">Sniper Feed</h1>
            <div className="flex flex-wrap items-center gap-1 rounded-lg border border-border bg-surface p-1">
              {FEED_TABS.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setTab(t.id)}
                  className={cn(
                    "rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
                    tab === t.id
                      ? "bg-primary/15 text-primary"
                      : "text-ink-muted hover:text-ink",
                  )}
                >
                  {t.label}
                </button>
              ))}
            </div>
          </div>

          <Link
            to="/deals"
            className="inline-flex items-center gap-1 text-xs font-medium text-ink-muted transition-colors hover:text-primary"
          >
            All Best Deals <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>

        {actNowQuery.isLoading ? (
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {Array.from({ length: 6 }).map((_, i) => (
              <Skeleton key={i} className="h-80" />
            ))}
          </div>
        ) : filteredItems.length > 0 ? (
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {filteredItems.map((item) => (
              <ListingCard key={item.id} card={item} rate={fxRate} />
            ))}
          </div>
        ) : tab === "all" && best_deals.length > 0 ? (
          <div className="space-y-3">
            <div className="rounded-xl border border-border bg-surface-sunken px-4 py-2.5 text-xs text-ink-muted">
              No fresh profitable ads at asking price right now — showing top active scored listings instead.
            </div>
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {best_deals.map((item) => (
                <ListingCard key={item.id} card={item} rate={fxRate} />
              ))}
            </div>
          </div>
        ) : (
          <Card>
            <EmptyState
              title={tab === "all" ? "Nothing worth sniping right now" : "No listings match this filter"}
              description={
                tab !== "all"
                  ? "Switch back to All Fresh to see every profitable opportunity."
                  : actNowQuery.data && actNowQuery.data.unpriced_fresh > 0 && live?.openrouter !== "ok"
                    ? `${actNowQuery.data.unpriced_fresh} fresh ads are waiting for an Algerian price, but OpenRouter is not responding.`
                    : live?.next
                      ? `New deals appear here as soon as a scan finds them. Next scan in ${formatDuration(nextIn)}.`
                      : "Create a search and enable auto-check to populate the Sniper Feed."
              }
              action={
                tab !== "all" ? (
                  <Button size="sm" variant="secondary" onClick={() => setTab("all")}>
                    Show All Fresh
                  </Button>
                ) : (
                  <Link to="/searches/new">
                    <Button size="sm" variant="primary">
                      Create Search
                    </Button>
                  </Link>
                )
              }
            />
          </Card>
        )}
      </section>

      {/* Bottom Operational Strip */}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader
            title="Price Drops & Alerts"
            subtitle="Recent drops and scan warnings"
            action={<BellRing className="h-4 w-4 text-ink-faint" />}
          />
          {alerts.length ? (
            <ul className="divide-y divide-border-subtle">
              {alerts.map((alert, index) => (
                <li
                  key={`${alert.type}-${index}`}
                  className="flex items-start justify-between gap-3 px-4 py-2.5 text-xs"
                >
                  <div className="min-w-0">
                    <p className="truncate font-medium text-ink">
                      {alert.type === "price_drop" && alert.listing_id ? (
                        <Link to={`/listings/${alert.listing_id}`} className="hover:text-primary hover:underline">
                          {alert.subject}
                        </Link>
                      ) : alert.search_id ? (
                        <Link to={`/searches/${alert.search_id}/results`} className="hover:text-primary hover:underline">
                          {alert.search_name || "Check failed"}
                        </Link>
                      ) : (
                        "Check failed"
                      )}
                    </p>
                    <p className="truncate text-[11px] text-ink-muted">{alert.message}</p>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    {alert.type === "price_drop" ? (
                      <Badge className="font-mono-num border-success-border bg-success-bg text-success-ink">
                        −{eur((alert.old_eur || 0) - (alert.new_eur || 0))}
                      </Badge>
                    ) : (
                      <Badge className="border-danger-border bg-danger-bg text-danger-ink">
                        {alert.status || "failed"}
                      </Badge>
                    )}
                    <span className="font-mono-num text-[10px] text-ink-faint">{timeAgo(alert.at)}</span>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState title="No alerts yet" description="Price drops and scan failures appear here." />
          )}
        </Card>

        <Card>
          <CardHeader
            title="Recent Scans"
            subtitle="Manual and scheduled runs"
            action={
              <Link to="/live" className="text-xs font-medium text-ink-muted hover:text-primary">
                Live →
              </Link>
            }
          />
          {recent_runs.length ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="text-ink-faint">
                  <tr className="border-b border-border-subtle">
                    <th className="px-4 py-2 font-medium">Search</th>
                    <th className="px-4 py-2 font-medium">Status</th>
                    <th className="px-4 py-2 text-right font-medium">New</th>
                    <th className="px-4 py-2 text-right font-medium">Total</th>
                    <th className="px-4 py-2 text-right font-medium">When</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border-subtle">
                  {recent_runs.map((run) => (
                    <tr key={run.id} className="transition-colors hover:bg-surface-hover/50">
                      <td className="max-w-44 truncate px-4 py-2 font-medium">
                        {run.search_id ? (
                          <Link to={`/searches/${run.search_id}/results`} className="hover:text-primary hover:underline">
                            {run.search_name || `Search #${run.search_id}`}
                          </Link>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="px-4 py-2">
                        <span
                          className={cn(
                            "font-mono-num inline-flex rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase",
                            run.status === "completed" || run.status === "success"
                              ? "border-success-border bg-success-bg text-success-ink"
                              : run.status === "running"
                                ? "border-info-border bg-info-bg text-info-ink"
                                : "border-danger-border bg-danger-bg text-danger-ink",
                          )}
                          title={run.error || undefined}
                        >
                          {run.status}
                        </span>
                      </td>
                      <td className="font-mono-num px-4 py-2 text-right text-ink">{run.new_count}</td>
                      <td className="font-mono-num px-4 py-2 text-right text-ink-muted">{run.results_total}</td>
                      <td className="font-mono-num px-4 py-2 text-right text-[11px] text-ink-faint">
                        {run.started_at ? dateShort(run.started_at) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState title="No runs yet" description="Run a search to populate scan history." />
          )}
        </Card>
      </div>
    </div>
  );
}
