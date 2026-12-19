import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Search as SearchIcon, Trash2 } from "lucide-react";
import { api, type PriceBookRow } from "../lib/api";
import { dzd } from "../lib/utils";
import { toast } from "../lib/toast";
import { Badge, Button, Card, CardHeader, EmptyState, Input, Skeleton } from "../components/ui";

function Row({ row }: { row: PriceBookRow }) {
  const queryClient = useQueryClient();
  const [value, setValue] = useState(row.median_dzd?.toString() ?? "");
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["price-book"] });
  const save = useMutation({
    mutationFn: () => api.ops.editPrice(row.id, Number(value)),
    onSuccess: () => {
      toast("Saved: manual price overrides AI", "success");
      refresh();
    },
    onError: (e) => toast(e instanceof Error ? e.message : "Failed", "error"),
  });
  const remove = useMutation({
    mutationFn: () => api.ops.deletePrice(row.id),
    onSuccess: () => {
      toast("Entry removed", "info");
      refresh();
    },
  });

  return (
    <li className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-sm transition-colors hover:bg-surface-hover/50">
      <div className="min-w-0 flex-1">
        <p className="truncate font-medium text-ink">{row.query || row.key}</p>
        <p className="font-mono-num truncate text-[11px] text-ink-muted">
          {row.key} · {row.ok ? `${dzd(row.low_dzd)} – ${dzd(row.high_dzd)}` : row.note}
        </p>
      </div>
      {row.manual ? (
        <Badge className="font-mono-num border-success-border bg-success-bg text-success-ink">Manual</Badge>
      ) : (
        <Badge className="font-mono-num uppercase">{row.confidence || "—"}</Badge>
      )}
      <div className="flex items-center gap-1.5">
        <Input
          className="font-mono-num h-8 w-32 text-xs"
          type="number"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder="median DA"
        />
        <Button size="sm" variant="primary" disabled={!value || save.isPending} onClick={() => save.mutate()}>
          Set
        </Button>
        <Button
          size="sm"
          variant="ghost"
          className="text-danger-text hover:bg-danger-ghost-hover"
          onClick={() => remove.mutate()}
          title="Delete entry"
        >
          <Trash2 className="h-3.5 w-3.5" />
        </Button>
      </div>
    </li>
  );
}

export default function PriceBook() {
  const [query, setQuery] = useState("");
  const [kindFilter, setKindFilter] = useState<"all" | "laptop" | "gpu" | "manual">("all");
  const { data, isLoading } = useQuery({ queryKey: ["price-book"], queryFn: api.ops.priceBook });

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (data || []).filter((row) => {
      if (kindFilter === "manual" && !row.manual) return false;
      if ((kindFilter === "laptop" || kindFilter === "gpu") && row.kind !== kindFilter) return false;
      if (!q) return true;
      return `${row.key} ${row.query} ${row.note}`.toLowerCase().includes(q);
    });
  }, [data, query, kindFilter]);

  if (isLoading || !data) return <Skeleton className="h-64" />;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold tracking-tight text-ink">Algerian Price Book</h1>
          <p className="text-xs text-ink-muted">
            One reference price per product config. Set your own median in DZD and it overrides web lookups forever.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <SearchIcon className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-faint" />
            <Input
              className="h-8 w-52 pl-8 text-xs"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search RTX 3070, i5g13…"
            />
          </div>
          <div className="flex items-center gap-1 rounded-lg border border-border bg-surface p-1">
            {(["all", "laptop", "gpu", "manual"] as const).map((k) => (
              <button
                key={k}
                type="button"
                onClick={() => setKindFilter(k)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium capitalize transition-colors ${
                  kindFilter === k ? "bg-primary/15 text-primary" : "text-ink-muted hover:text-ink"
                }`}
              >
                {k}
              </button>
            ))}
          </div>
        </div>
      </div>

      <Card>
        <CardHeader
          title={
            <span className="font-mono-num">
              {filtered.length} / {data.length} product configs
            </span>
          }
        />
        {filtered.length ? (
          <ul className="divide-y divide-border-subtle">
            {filtered.map((row) => (
              <Row key={row.id} row={row} />
            ))}
          </ul>
        ) : (
          <EmptyState
            title="No matching entries"
            description="Try a different filter or run a scan to populate the Price Book."
          />
        )}
      </Card>
    </div>
  );
}
