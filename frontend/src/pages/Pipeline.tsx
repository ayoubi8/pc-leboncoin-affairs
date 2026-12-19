import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ArrowRight, ChevronDown, ChevronUp, RotateCcw } from "lucide-react";
import { api, type PipelineRow } from "../lib/api";
import { cn, dzd, eur, imageUrl } from "../lib/utils";
import { toast } from "../lib/toast";
import { Button, Card, EmptyState, Input, Skeleton } from "../components/ui";

const BOARD_STAGES: { key: string; label: string; next?: string; nextLabel?: string; accent: string }[] = [
  { key: "contacted", label: "Contacted", next: "bought", nextLabel: "Bought", accent: "border-t-cyan-400" },
  { key: "bought", label: "Bought", next: "shipped", nextLabel: "Shipped", accent: "border-t-amber-400" },
  { key: "shipped", label: "Shipped", next: "sold", nextLabel: "Sold", accent: "border-t-indigo-400" },
  { key: "sold", label: "Sold", accent: "border-t-primary" },
];

function KanbanCard({
  row,
  next,
  nextLabel,
}: {
  row: PipelineRow;
  next?: string;
  nextLabel?: string;
}) {
  const queryClient = useQueryClient();
  const [paid, setPaid] = useState(row.bought_price_eur?.toString() ?? "");
  const [sold, setSold] = useState(row.sold_price_dzd?.toString() ?? "");
  const thumb = imageUrl((row.images || [])[0]);

  const mutation = useMutation({
    mutationFn: (payload: { status: string; bought_price_eur?: number | null; sold_price_dzd?: number | null }) =>
      api.ops.setPipeline(row.id, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["pipeline"] });
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      toast("Deal updated", "success");
    },
    onError: (err) => toast(err instanceof Error ? err.message : "Update failed", "error"),
  });

  const num = (value: string) => (value.trim() === "" ? null : Number(value));

  return (
    <div className="space-y-2.5 rounded-lg border border-border bg-surface-sunken p-2.5 transition-colors hover:border-border-strong">
      <div className="flex gap-2.5">
        <Link
          to={`/listings/${row.id}`}
          className="h-14 w-20 shrink-0 overflow-hidden rounded-md bg-surface-inset"
        >
          {thumb ? (
            <img src={thumb} alt="" referrerPolicy="no-referrer" className="h-full w-full object-cover" />
          ) : (
            <div className="flex h-full items-center justify-center text-[10px] text-ink-faint">—</div>
          )}
        </Link>
        <div className="min-w-0 flex-1">
          <Link
            to={`/listings/${row.id}`}
            className="line-clamp-2 text-xs font-semibold text-ink hover:text-primary"
          >
            {row.subject}
          </Link>
          <p className="font-mono-num mt-0.5 text-[11px] text-ink-muted">
            Ask {eur(row.price_eur)}
            {row.city ? ` · ${row.city}` : ""}
          </p>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-1.5 text-[10px]">
        <label className="space-y-0.5">
          <span className="text-ink-faint">Paid (€)</span>
          <Input
            type="number"
            className="font-mono-num h-7 px-2 py-1 text-xs"
            value={paid}
            onChange={(e) => setPaid(e.target.value)}
            placeholder="—"
          />
        </label>
        <label className="space-y-0.5">
          <span className="text-ink-faint">Sold (DA)</span>
          <Input
            type="number"
            className="font-mono-num h-7 px-2 py-1 text-xs"
            value={sold}
            onChange={(e) => setSold(e.target.value)}
            placeholder="—"
          />
        </label>
      </div>

      {row.realised ? (
        <div
          className={cn(
            "font-mono-num rounded-md border px-2 py-1 text-[11px] font-semibold",
            row.realised.profit_eur >= 0
              ? "border-success-border bg-success-bg text-success-ink"
              : "border-danger-border bg-danger-bg text-danger-ink",
          )}
        >
          {row.realised.profit_eur >= 0 ? "+" : "−"}
          {eur(Math.abs(row.realised.profit_eur))} ({row.realised.margin_pct}%) · {dzd(row.sold_price_dzd)}
        </div>
      ) : null}

      <div className="flex items-center gap-1.5 pt-0.5">
        <Button
          size="sm"
          variant="secondary"
          className="h-7 flex-1 text-[11px]"
          disabled={mutation.isPending}
          onClick={() =>
            mutation.mutate({
              status: sold ? "sold" : paid ? "bought" : row.pipeline_status,
              bought_price_eur: num(paid),
              sold_price_dzd: num(sold),
            })
          }
        >
          Save
        </Button>
        {next && nextLabel ? (
          <Button
            size="sm"
            variant="primary"
            className="h-7 flex-1 text-[11px]"
            disabled={mutation.isPending}
            onClick={() => mutation.mutate({ status: next })}
          >
            {nextLabel}
            <ArrowRight className="h-3 w-3" />
          </Button>
        ) : null}
      </div>
    </div>
  );
}

export default function Pipeline() {
  const queryClient = useQueryClient();
  const [showSkipped, setShowSkipped] = useState(false);
  const { data, isLoading } = useQuery({ queryKey: ["pipeline"], queryFn: api.ops.pipeline });

  const restoreMutation = useMutation({
    mutationFn: (id: number) => api.ops.setPipeline(id, { status: "contacted" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["pipeline"] });
      toast("Restored to Contacted", "info");
    },
  });

  if (isLoading || !data) {
    return (
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-20" />
          ))}
        </div>
        <div className="grid gap-4 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-72" />
          ))}
        </div>
      </div>
    );
  }

  const skippedRows = data.rows.filter((r) => r.pipeline_status === "skipped");

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-lg font-bold tracking-tight text-ink">Pipeline Kanban</h1>
        <p className="text-xs text-ink-muted">
          Move deals from first contact to resale. Real outcomes automatically calibrate your average discount and resale haircut.
        </p>
      </div>

      {/* Summary Strip */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Card className="p-4">
          <p className="text-xs text-ink-muted">Tracked Deals</p>
          <p className="font-mono-num mt-1 text-2xl font-bold text-ink">{data.count}</p>
        </Card>
        <Card className="p-4">
          <p className="text-xs text-ink-muted">Sold</p>
          <p className="font-mono-num mt-1 text-2xl font-bold text-primary">{data.sold}</p>
        </Card>
        <Card className="p-4">
          <p className="text-xs text-ink-muted">Realised Profit</p>
          <p
            className={cn(
              "font-mono-num mt-1 text-2xl font-bold",
              data.realised_profit_eur >= 0 ? "text-success-ink" : "text-danger-ink",
            )}
          >
            {data.realised_profit_eur >= 0 ? "+" : "−"}
            {eur(Math.abs(data.realised_profit_eur))}
          </p>
        </Card>
        <Card className="p-4">
          <p className="text-xs text-ink-muted">Learned Calibration</p>
          <p className="font-mono-num mt-2 text-xs font-semibold text-ink-secondary">
            Discount {data.learned.avg_discount_pct}% · Haircut {data.learned.resale_haircut_pct}%
          </p>
        </Card>
      </div>

      {/* 4-Column Kanban Board */}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        {BOARD_STAGES.map((stage) => {
          const rows = data.rows.filter((r) => r.pipeline_status === stage.key);
          const capitalEur = rows.reduce(
            (sum, r) => sum + (r.bought_price_eur ?? r.price_eur ?? 0),
            0,
          );
          const stageProfit = rows.reduce(
            (sum, r) => sum + (r.realised?.profit_eur ?? 0),
            0,
          );
          return (
            <Card key={stage.key} className={cn("flex flex-col border-t-2", stage.accent)}>
              <div className="flex items-center justify-between border-b border-border-subtle px-3.5 py-2.5">
                <div className="flex items-center gap-2">
                  <h2 className="text-xs font-bold uppercase tracking-wider text-ink">
                    {stage.label}
                  </h2>
                  <span className="font-mono-num rounded-full bg-surface-muted px-2 py-0.5 text-[10px] font-bold text-ink-label">
                    {rows.length}
                  </span>
                </div>
                <span className="font-mono-num text-[10px] font-semibold text-ink-muted">
                  {stage.key === "sold" && stageProfit !== 0
                    ? `${stageProfit >= 0 ? "+" : "−"}${eur(Math.abs(stageProfit))}`
                    : capitalEur > 0
                      ? eur(capitalEur)
                      : "—"}
                </span>
              </div>
              <div className="flex-1 space-y-2.5 p-2.5">
                {rows.length ? (
                  rows.map((row) => (
                    <KanbanCard
                      key={row.id}
                      row={row}
                      next={stage.next}
                      nextLabel={stage.nextLabel}
                    />
                  ))
                ) : (
                  <p className="py-8 text-center text-[11px] text-ink-faint">Empty</p>
                )}
              </div>
            </Card>
          );
        })}
      </div>

      {/* Collapsible Skipped Tray */}
      {skippedRows.length > 0 ? (
        <Card>
          <button
            type="button"
            onClick={() => setShowSkipped((v) => !v)}
            className="flex w-full items-center justify-between px-4 py-3 text-xs font-semibold text-ink-muted hover:text-ink"
          >
            <span>Skipped Deals ({skippedRows.length})</span>
            {showSkipped ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
          </button>
          {showSkipped ? (
            <ul className="divide-y divide-border-subtle border-t border-border-subtle">
              {skippedRows.map((row) => (
                <li key={row.id} className="flex items-center justify-between gap-3 px-4 py-2 text-xs">
                  <Link to={`/listings/${row.id}`} className="min-w-0 flex-1 truncate text-ink-muted hover:text-ink">
                    {row.subject}
                  </Link>
                  <span className="font-mono-num text-ink-faint">{eur(row.price_eur)}</span>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-7 text-[11px]"
                    onClick={() => restoreMutation.mutate(row.id)}
                  >
                    <RotateCcw className="h-3 w-3" /> Restore
                  </Button>
                </li>
              ))}
            </ul>
          ) : null}
        </Card>
      ) : null}

      {!data.count ? (
        <Card>
          <EmptyState
            title="Pipeline is empty"
            description="Click the message icon on any deal card or press Contacted on Telegram to start tracking."
          />
        </Card>
      ) : null}
    </div>
  );
}
