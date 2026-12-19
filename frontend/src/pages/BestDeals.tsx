import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { cn } from "../lib/utils";
import { Card, EmptyState, Skeleton } from "../components/ui";
import ListingCard from "../components/ListingCard";

type VerdictFilter = "all" | "great" | "good" | "favorites";
type SortMode = "opportunity" | "newest" | "profit";

export default function BestDeals() {
  const [filter, setFilter] = useState<VerdictFilter>("all");
  const [sort, setSort] = useState<SortMode>("opportunity");

  const { data, isLoading } = useQuery({ queryKey: ["best-deals"], queryFn: api.listings.bestDeals });
  const { data: settings } = useQuery({ queryKey: ["settings"], queryFn: api.settings.get, staleTime: 60_000 });
  const fxRate = settings?.eur_dzd_parallel ?? 280;

  const items = useMemo(() => {
    const base = (data || []).filter((item) => {
      if (filter === "great") return item.ai_verdict_label === "great";
      if (filter === "good") return item.ai_verdict_label === "good";
      if (filter === "favorites") return Boolean(item.is_favorite);
      return true;
    });
    const list = [...base];
    list.sort((a, b) => {
      if (sort === "newest") {
        return (a.age_hours ?? 1e9) - (b.age_hours ?? 1e9);
      }
      if (sort === "profit") {
        return (b.profit_ask_eur ?? b.ai_profit_eur ?? -1e9) - (a.profit_ask_eur ?? a.ai_profit_eur ?? -1e9);
      }
      const scoreA = (a.ai_profit_eur ?? 0) * (0.5 + (a.freshness_score ?? 50) / 200);
      const scoreB = (b.ai_profit_eur ?? 0) * (0.5 + (b.freshness_score ?? 50) / 200);
      return scoreB - scoreA;
    });
    return list;
  }, [data, filter, sort]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold tracking-tight text-ink">Best Deals</h1>
          <p className="text-xs text-ink-muted">
            Every priced active listing with a verdict, ranked by resale profit weighted by freshness.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1 rounded-lg border border-border bg-surface p-1">
            {(
              [
                { id: "all", label: "All" },
                { id: "great", label: "Great" },
                { id: "good", label: "Good" },
                { id: "favorites", label: "Favorites" },
              ] as const
            ).map((f) => (
              <button
                key={f.id}
                type="button"
                onClick={() => setFilter(f.id)}
                className={cn(
                  "rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
                  filter === f.id ? "bg-primary/15 text-primary" : "text-ink-muted hover:text-ink",
                )}
              >
                {f.label}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1 rounded-lg border border-border bg-surface p-1">
            {(
              [
                { id: "opportunity", label: "Opportunity" },
                { id: "newest", label: "Newest" },
                { id: "profit", label: "Profit" },
              ] as const
            ).map((s) => (
              <button
                key={s.id}
                type="button"
                onClick={() => setSort(s.id)}
                className={cn(
                  "rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
                  sort === s.id ? "bg-surface-muted text-ink" : "text-ink-muted hover:text-ink",
                )}
              >
                {s.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-80" />
          ))}
        </div>
      ) : items.length ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {items.map((card) => (
            <ListingCard key={card.id} card={card} rate={fxRate} />
          ))}
        </div>
      ) : (
        <Card>
          <EmptyState
            title={filter === "all" ? "No verdicts yet" : "No deals match this filter"}
            description="Ads get a verdict automatically once they are priced in Algeria."
          />
        </Card>
      )}
    </div>
  );
}
