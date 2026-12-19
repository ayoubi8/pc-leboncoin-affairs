import { useState, type MouseEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { AlertTriangle, Check, Copy, ExternalLink, MessageSquare, Star, X } from "lucide-react";
import { api, type ListingCard as ListingCardType } from "../lib/api";
import {
  cn,
  compactDzd,
  dzd,
  eur,
  imageUrl,
  quickFrenchOffer,
  recommendedOfferEur,
} from "../lib/utils";
import { toast } from "../lib/toast";
import { DealBadge } from "./ui";

export function ageLabel(hours: number | null | undefined): string {
  if (hours === null || hours === undefined) return "";
  if (hours < 1) return `${Math.max(1, Math.round(hours * 60))} min ago`;
  if (hours < 48) return `${Math.round(hours)} h ago`;
  return `${Math.round(hours / 24)} d ago`;
}

function freshnessPillStyle(hours: number | null | undefined, isActive: boolean): string {
  if (!isActive) return "bg-danger/90 text-white border-danger-border";
  if (hours === null || hours === undefined) return "bg-surface/85 text-ink-secondary border-border-control";
  if (hours <= 1) return "bg-primary text-on-primary border-primary font-bold shadow-[0_0_12px_rgba(16,185,129,0.65)]";
  if (hours <= 24) return "bg-[#0d1f19]/90 text-emerald-300 border-emerald-500/40";
  if (hours <= 72) return "bg-[#241b0c]/90 text-amber-300 border-amber-500/40";
  return "bg-[#0b0e14]/85 text-slate-300 border-slate-600/40";
}

function buildChips(specs: Record<string, any>): string[] {
  const chips: string[] = [];
  if (specs.cpu) chips.push(String(specs.cpu).toUpperCase());
  if (specs.ram_gb) chips.push(`${specs.ram_gb} GB`);
  if (specs.storage_gb) {
    chips.push(specs.storage_gb >= 1000 ? `${specs.storage_gb / 1000} TB` : `${specs.storage_gb} GB`);
  }
  if (specs.gpu) chips.push(String(specs.gpu));
  return chips.slice(0, 4);
}

export default function ListingCard({
  card,
  rate,
  selectable = false,
  selected = false,
  onToggle,
}: {
  card: ListingCardType;
  rate?: number;
  selectable?: boolean;
  selected?: boolean;
  onToggle?: (id: number) => void;
}) {
  const queryClient = useQueryClient();
  const { data: settings } = useQuery({
    queryKey: ["settings"],
    queryFn: api.settings.get,
    staleTime: 60_000,
    enabled: rate === undefined,
  });
  const fxRate = rate ?? settings?.eur_dzd_parallel ?? 280;

  const images = (card.images || []).map(imageUrl).filter(Boolean) as string[];
  const [imgIndex, setImgIndex] = useState(0);
  const [copied, setCopied] = useState(false);

  const activeImage = images[imgIndex] || images[0] || null;
  const chips = buildChips(card.specs || {});

  const profitEur = card.profit_ask_eur ?? card.ai_profit_eur ?? null;
  const profitDzd = profitEur !== null ? Math.round(profitEur * fxRate) : null;
  const landedEur = card.dz_landed_dzd && fxRate > 0 ? Math.round(card.dz_landed_dzd / fxRate) : null;
  const roiPct =
    profitEur !== null && landedEur && landedEur > 0
      ? Math.round((profitEur / landedEur) * 100)
      : null;

  const offerEur = recommendedOfferEur(card.price_eur, card.target_expected_eur);
  const isContacted = card.pipeline_status === "contacted";
  const isFav = Boolean(card.is_favorite);
  const warningFlag = card.screen_skip || (card.risk_flags || []).find((f) => !f.includes("positive")) || "";

  function invalidateLists() {
    queryClient.invalidateQueries({ queryKey: ["actNow"] });
    queryClient.invalidateQueries({ queryKey: ["best-deals"] });
    queryClient.invalidateQueries({ queryKey: ["results"] });
    queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    queryClient.invalidateQueries({ queryKey: ["pipeline"] });
  }

  const favMutation = useMutation({
    mutationFn: () => api.ops.toggleFavorite(card.id, !isFav),
    onSuccess: (res) => {
      invalidateLists();
      toast(res.is_favorite ? "Saved to Favorites" : "Removed from Favorites", "info");
    },
    onError: (err) => toast(err instanceof Error ? err.message : "Could not update favorite", "error"),
  });

  const pipelineMutation = useMutation({
    mutationFn: (status: string) => api.ops.setPipeline(card.id, { status }),
    onSuccess: (res) => {
      invalidateLists();
      const label =
        res.status === "contacted"
          ? "Marked as contacted"
          : res.status === "skipped"
            ? "Skipped"
            : "Status cleared";
      toast(label, "success");
    },
    onError: (err) => toast(err instanceof Error ? err.message : "Could not update status", "error"),
  });

  function handleScrub(event: MouseEvent<HTMLDivElement>) {
    if (images.length <= 1) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(0.999, (event.clientX - rect.left) / rect.width));
    const idx = Math.floor(ratio * images.length);
    if (idx !== imgIndex) setImgIndex(idx);
  }

  function handleCopyOffer(event: MouseEvent<HTMLButtonElement>) {
    event.preventDefault();
    event.stopPropagation();
    const msg = quickFrenchOffer(card.subject, offerEur, "direct");
    navigator.clipboard?.writeText(msg).catch(() => {});
    setCopied(true);
    toast(offerEur ? `Offer (${offerEur} €) copied in French` : "French message copied", "success");
    window.setTimeout(() => setCopied(false), 1800);
  }

  return (
    <div
      className={cn(
        "group relative flex flex-col overflow-hidden rounded-xl border bg-surface transition-all duration-200 hover:-translate-y-0.5 hover:border-border-strong hover:shadow-[0_12px_32px_-14px_rgba(0,0,0,0.8)]",
        selected ? "border-primary ring-1 ring-primary" : "border-border",
        card.pipeline_status === "skipped" && "opacity-60",
      )}
    >
      {selectable ? (
        <label
          onClick={(e) => e.stopPropagation()}
          className="absolute left-2.5 bottom-2.5 z-20 flex h-6 w-6 cursor-pointer items-center justify-center rounded-md border border-border-control bg-surface/90 backdrop-blur-sm"
          style={{ bottom: "auto", top: "2.6rem" }}
        >
          <input
            type="checkbox"
            className="h-3.5 w-3.5 accent-primary"
            checked={selected}
            onChange={() => onToggle?.(card.id)}
          />
        </label>
      ) : null}

      {/* Photo Stage with Hover Scrub */}
      <Link to={`/listings/${card.id}`} className="block">
        <div
          className="relative aspect-video overflow-hidden bg-surface-sunken"
          onMouseMove={handleScrub}
          onMouseLeave={() => setImgIndex(0)}
        >
          {activeImage ? (
            <img
              src={activeImage}
              alt={card.subject}
              loading="lazy"
              referrerPolicy="no-referrer"
              className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
            />
          ) : (
            <div className="flex h-full items-center justify-center text-xs text-ink-faint">No photo</div>
          )}

          {/* Subtle bottom gradient vignette for legibility */}
          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-12 bg-gradient-to-t from-black/65 to-transparent" />

          {/* Top-left Freshness Pill */}
          <div className="absolute left-2.5 top-2.5 flex items-center gap-1.5">
            {!card.is_active ? (
              <span className="font-mono-num rounded-full border px-2 py-0.5 text-[10px] font-bold backdrop-blur-sm bg-danger/90 text-white border-danger-border">
                Gone / sold
              </span>
            ) : card.age_hours !== null && card.age_hours !== undefined ? (
              <span
                className={cn(
                  "font-mono-num rounded-full border px-2 py-0.5 text-[10px] font-semibold backdrop-blur-sm",
                  freshnessPillStyle(card.age_hours, card.is_active),
                )}
              >
                {ageLabel(card.age_hours)}
              </span>
            ) : null}
          </div>

          {/* Top-right Shipping Pill */}
          <div className="absolute right-2.5 top-2.5">
            {card.ship_ok === "yes" ? (
              <span className="rounded-full border border-white/15 bg-[#0b0e14]/80 px-2 py-0.5 text-[10px] font-semibold text-emerald-300 backdrop-blur-sm">
                Delivery ✓
              </span>
            ) : card.ship_ok === "no" ? (
              <span className="rounded-full border border-amber-500/40 bg-[#241b0c]/85 px-2 py-0.5 text-[10px] font-semibold text-amber-300 backdrop-blur-sm">
                Pickup only
              </span>
            ) : null}
          </div>

          {/* Bottom-right Photo Count */}
          {images.length > 0 ? (
            <span className="font-mono-num absolute bottom-2 right-2.5 rounded-md border border-white/10 bg-[#0b0e14]/75 px-1.5 py-0.5 text-[10px] text-slate-200 backdrop-blur-sm">
              {images.length} photo{images.length === 1 ? "" : "s"}
            </span>
          ) : null}

          {/* Scrub indicator bars */}
          {images.length > 1 ? (
            <div className="pointer-events-none absolute inset-x-2.5 bottom-1.5 flex gap-1 pr-16 opacity-0 transition-opacity group-hover:opacity-100">
              {images.slice(0, 8).map((_, idx) => (
                <span
                  key={idx}
                  className={cn(
                    "h-0.5 flex-1 rounded-full transition-colors",
                    idx === imgIndex ? "bg-primary" : "bg-white/35",
                  )}
                />
              ))}
            </div>
          ) : null}
        </div>
      </Link>

      {/* Card Body */}
      <div className="flex flex-1 flex-col gap-2.5 p-3.5">
        <div className="flex items-start justify-between gap-2">
          <Link
            to={`/listings/${card.id}`}
            className="line-clamp-1 text-sm font-semibold text-ink transition-colors hover:text-primary"
            title={card.subject}
          >
            {card.subject}
          </Link>
          {card.ai_verdict_label ? <DealBadge label={card.ai_verdict_label} /> : null}
        </div>

        {/* Profit Hero Banner */}
        {profitEur !== null ? (
          <div
            className={cn(
              "flex items-baseline justify-between gap-2 rounded-lg border px-2.5 py-2",
              profitEur >= 0
                ? "border-success-border bg-success-bg"
                : "border-danger-border bg-danger-bg",
            )}
            title="Estimated profit after Porsay shipping and resale haircut"
          >
            <span
              className={cn(
                "font-mono-num text-sm font-bold",
                profitEur >= 0 ? "text-success-ink" : "text-danger-ink",
              )}
            >
              {profitEur >= 0 ? "+" : "−"}
              {eur(Math.abs(profitEur))}
            </span>
            <span
              className={cn(
                "font-mono-num truncate text-[11px]",
                profitEur >= 0 ? "text-success-soft-ink/90" : "text-danger-soft-ink/90",
              )}
            >
              ({profitDzd !== null && profitDzd >= 0 ? "+" : ""}
              {profitDzd !== null ? dzd(profitDzd) : "—"}
              {roiPct !== null ? ` · ${roiPct}% ROI` : ""})
            </span>
          </div>
        ) : (
          <div className="flex items-center justify-between rounded-lg border border-border-subtle bg-surface-muted/60 px-2.5 py-2 text-[11px] text-ink-muted">
            <span>Not priced in DZ yet</span>
            <Link to={`/listings/${card.id}`} className="font-medium text-primary hover:underline">
              Price it →
            </Link>
          </div>
        )}

        {/* Always-Visible 3-Column Economics Strip */}
        <div className="grid grid-cols-3 gap-2 border-b border-border-subtle pb-2.5">
          <div>
            <p className="text-[10px] uppercase tracking-wider text-ink-faint">Ask</p>
            <p className="font-mono-num text-xs font-semibold text-ink">{eur(card.price_eur)}</p>
          </div>
          <div>
            <p className="text-[10px] uppercase tracking-wider text-ink-faint">Landed</p>
            <p className="font-mono-num text-xs font-semibold text-ink-secondary">
              {landedEur !== null ? eur(landedEur) : "—"}
            </p>
          </div>
          <div className="text-right">
            <p className="text-[10px] uppercase tracking-wider text-ink-faint">DZ Market</p>
            <p className="font-mono-num text-xs font-semibold text-ink">
              {compactDzd(card.dz_price_median_dzd)}
            </p>
          </div>
        </div>

        {/* Spec Chips */}
        {chips.length > 0 ? (
          <div className="flex flex-wrap gap-1.5">
            {chips.map((chip) => (
              <span
                key={chip}
                className="font-mono-num rounded-md border border-border-subtle bg-surface-muted/70 px-1.5 py-0.5 text-[10px] text-ink-label"
              >
                {chip}
              </span>
            ))}
          </div>
        ) : null}

        {/* Target Note or Risk Warning */}
        {card.target_status && card.target_status !== "above" && card.target_note ? (
          <p className="truncate rounded-md border border-info-border bg-info-bg px-2 py-1 text-[10px] font-medium text-info-ink">
            {card.target_status === "in" ? "🎯 " : "🟢 "}
            {card.target_note}
          </p>
        ) : warningFlag ? (
          <p className="flex items-center gap-1 truncate text-[10px] text-warning-ink" title={warningFlag}>
            <AlertTriangle className="h-3 w-3 shrink-0" />
            <span className="truncate">{warningFlag}</span>
          </p>
        ) : null}

        {/* 1-Click Action Footer */}
        <div className="mt-auto flex items-center gap-1.5 pt-1">
          <button
            type="button"
            onClick={handleCopyOffer}
            className="inline-flex h-8 flex-1 items-center justify-center gap-1.5 rounded-lg bg-primary px-2.5 text-[11px] font-semibold text-on-primary transition-all hover:bg-primary-hover hover:shadow-[0_0_16px_-4px_rgba(16,185,129,0.55)]"
            title="Copy tailored French Leboncoin shipping offer"
          >
            {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
            <span className="font-mono-num truncate">
              {copied ? "Copied!" : offerEur ? `Copy Offer ${offerEur} €` : "Copy Offer"}
            </span>
          </button>

          <a
            href={card.url}
            target="_blank"
            rel="noreferrer"
            onClick={(e) => e.stopPropagation()}
            className="inline-flex h-8 shrink-0 items-center justify-center gap-1 rounded-lg border border-border-control bg-surface-muted/70 px-2.5 text-[11px] font-medium text-ink-soft transition-colors hover:border-border-strong hover:bg-surface-hover"
            title="Open ad on Leboncoin"
          >
            <span>Open</span>
            <ExternalLink className="h-3 w-3" />
          </a>

          <button
            type="button"
            disabled={favMutation.isPending}
            onClick={() => favMutation.mutate()}
            className={cn(
              "inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border transition-colors",
              isFav
                ? "border-warning-border bg-warning-bg text-warning-ink"
                : "border-border-control bg-surface-muted/60 text-ink-muted hover:border-border-strong hover:text-ink",
            )}
            title={isFav ? "Remove from favorites" : "Save to favorites"}
            aria-label="Toggle favorite"
          >
            <Star className={cn("h-3.5 w-3.5", isFav && "fill-current")} />
          </button>

          <button
            type="button"
            disabled={pipelineMutation.isPending}
            onClick={() => pipelineMutation.mutate(isContacted ? "" : "contacted")}
            className={cn(
              "inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border transition-colors",
              isContacted
                ? "border-info-border bg-info-bg text-info-ink"
                : "border-border-control bg-surface-muted/60 text-ink-muted hover:border-border-strong hover:text-ink",
            )}
            title={isContacted ? "Unmark contacted" : "Mark as contacted"}
            aria-label="Toggle contacted"
          >
            <MessageSquare className="h-3.5 w-3.5" />
          </button>

          <button
            type="button"
            disabled={pipelineMutation.isPending}
            onClick={() => pipelineMutation.mutate(card.pipeline_status === "skipped" ? "" : "skipped")}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-border-control bg-surface-muted/60 text-ink-muted transition-colors hover:border-danger-border hover:bg-danger-bg hover:text-danger-ink"
            title="Skip this offer"
            aria-label="Skip listing"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>
  );
}
