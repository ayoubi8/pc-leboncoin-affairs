import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router-dom";
import {
  AlertTriangle,
  ArrowLeft,
  Calculator,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Copy,
  ExternalLink,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Star,
  X,
} from "lucide-react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, type QuoteResponse } from "../lib/api";
import {
  cn,
  conditionLabel,
  dateShort,
  dzd,
  eur,
  imageUrl,
  quickFrenchOffer,
  recommendedOfferEur,
} from "../lib/utils";
import { toast } from "../lib/toast";
import { Badge, Button, Card, CardHeader, Input, Label, Select, Skeleton, Textarea } from "../components/ui";
import { ageLabel } from "../components/ListingCard";

const VERDICT_BOX: Record<string, string> = {
  great: "border-success-border bg-success-bg/60 glow-emerald",
  good: "border-success-border bg-success-bg/40",
  fair: "border-warning-border bg-warning-bg/40",
  skip: "border-border-control bg-surface-sunken",
};

const VERDICT_BADGE: Record<string, string> = {
  great: "border-success-border bg-primary text-on-primary",
  good: "border-success-border bg-success-bg text-success-ink",
  fair: "border-warning-border bg-warning-bg text-warning-ink",
  skip: "border-border-control bg-surface-muted text-ink-label",
};

const PIPELINE_STEPS = [
  { key: "contacted", label: "Contacted" },
  { key: "bought", label: "Bought" },
  { key: "shipped", label: "Shipped" },
  { key: "sold", label: "Sold" },
] as const;

function confDotClass(level?: string | null): string {
  if (level === "high") return "bg-primary shadow-[0_0_6px_rgba(16,185,129,0.7)]";
  if (level === "medium") return "bg-warning-ink";
  return "bg-ink-faint/50";
}

function parseAgeHours(iso?: string | null): number | null {
  if (!iso) return null;
  const normalized = iso.includes("T") ? iso : iso.replace(" ", "T");
  const withTz = normalized.endsWith("Z") || /[+-]\d{2}:\d{2}$/.test(normalized) ? normalized : `${normalized}Z`;
  const ts = Date.parse(withTz);
  if (Number.isNaN(ts)) return null;
  return Math.max(0, (Date.now() - ts) / 3600000);
}

export default function ListingDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const listingId = Number(id);
  const queryClient = useQueryClient();

  const { data: listing, isLoading, isError, error } = useQuery({
    queryKey: ["listing", listingId],
    queryFn: () => api.listings.get(listingId),
  });
  const { data: settings } = useQuery({
    queryKey: ["settings"],
    queryFn: api.settings.get,
    staleTime: 60_000,
  });

  const [activeImage, setActiveImage] = useState(0);
  const [lightboxOpen, setLightboxOpen] = useState(false);

  const [offerEur, setOfferEur] = useState<number>(0);
  const [tone, setTone] = useState<"direct" | "friendly" | "firm">("direct");
  const [messageText, setMessageText] = useState("");
  const [messageDirty, setMessageDirty] = useState(false);

  const [showShippingOverride, setShowShippingOverride] = useState(false);
  const [showManualPrice, setShowManualPrice] = useState(false);
  const [myPrice, setMyPrice] = useState("");
  const [weight, setWeight] = useState("");
  const [kind, setKind] = useState<"laptop" | "gpu" | "custom">("laptop");
  const [box, setBox] = useState({ l: "", w: "", h: "" });
  const [quote, setQuote] = useState<QuoteResponse | null>(null);

  const initRef = useRef<number | null>(null);

  useEffect(() => {
    if (!listing || initRef.current === listing.id) return;
    initRef.current = listing.id;
    const ask = listing.price_eur ?? 0;
    const initialOffer =
      recommendedOfferEur(
        ask,
        listing.negotiation?.target_eur,
        listing.ai_verdict?.max_buy_price_eur ?? listing.ai_verdict?.numbers?.max_buy_for_good_eur,
      ) ?? Math.round(ask);
    setOfferEur(initialOffer);
    setKind(listing.specs?.gpu && !listing.specs?.cpu ? "gpu" : "laptop");
    setMessageText(quickFrenchOffer(listing.subject, initialOffer || null, "direct"));
    setMessageDirty(false);
    setQuote(null);
  }, [listing]);

  // Keep French message live-synced with slider & tone unless user typed manually or ran AI rewrite
  useEffect(() => {
    if (!listing || messageDirty) return;
    setMessageText(quickFrenchOffer(listing.subject, offerEur || null, tone));
  }, [listing, offerEur, tone, messageDirty]);

  const refreshListing = () => {
    queryClient.invalidateQueries({ queryKey: ["listing", listingId] });
    queryClient.invalidateQueries({ queryKey: ["actNow"] });
    queryClient.invalidateQueries({ queryKey: ["best-deals"] });
    queryClient.invalidateQueries({ queryKey: ["dashboard"] });
  };

  const dzMutation = useMutation({
    mutationFn: () => api.listings.refreshDz(listingId),
    onSuccess: (data) => {
      queryClient.setQueryData(["listing", listingId], data);
      if (data.dz_price_median_dzd) toast("Algerian price updated", "success");
      else toast(data.dz_error || "No Algerian price found", "error");
    },
    onError: (err: Error) => toast(err.message, "error"),
  });

  // Auto-lookup Algerian price only once for clean, non-rejected listings
  const autoAsked = useRef<number | null>(null);
  useEffect(() => {
    if (
      listing &&
      !listing.screen_skip &&
      !listing.dz_price_median_dzd &&
      !listing.dz_error &&
      autoAsked.current !== listing.id
    ) {
      autoAsked.current = listing.id;
      dzMutation.mutate();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listing]);

  const recheckMutation = useMutation({
    mutationFn: () => api.ops.recheck(listingId),
    onSuccess: (result) => {
      if (result.state === "gone") toast("This ad is gone (sold or removed)", "error");
      else if (result.state === "active") toast("Still online ✓", "success");
      else toast("Could not verify (Leboncoin may be blocking the check)", "error");
      refreshListing();
    },
    onError: (err: Error) => toast(err.message, "error"),
  });

  const favMutation = useMutation({
    mutationFn: () => api.ops.toggleFavorite(listingId, !listing?.is_favorite),
    onSuccess: (res) => {
      refreshListing();
      toast(res.is_favorite ? "Saved to Favorites" : "Removed from Favorites", "info");
    },
    onError: (err: Error) => toast(err.message, "error"),
  });

  const myPriceMutation = useMutation({
    mutationFn: () => api.ops.setMyPrice(listingId, Number(myPrice)),
    onSuccess: () => {
      toast("Saved. This price now applies to every similar ad.", "success");
      setMyPrice("");
      setShowManualPrice(false);
      refreshListing();
      queryClient.invalidateQueries({ queryKey: ["price-book"] });
    },
    onError: (err: Error) => toast(err.message, "error"),
  });

  const pipelineMutation = useMutation({
    mutationFn: (status: string) => api.ops.setPipeline(listingId, { status }),
    onSuccess: () => {
      refreshListing();
      queryClient.invalidateQueries({ queryKey: ["pipeline"] });
      toast("Pipeline updated", "success");
    },
    onError: (err: Error) => toast(err.message, "error"),
  });

  const verdictMutation = useMutation({
    mutationFn: () => api.listings.verdict(listingId, offerEur > 0 ? offerEur : null),
    onSuccess: (data) => {
      queryClient.setQueryData(["listing", listingId], data);
      queryClient.invalidateQueries({ queryKey: ["best-deals"] });
      toast("AI verdict updated", "success");
    },
    onError: (err: Error) => toast(err.message, "error"),
  });

  const quoteMutation = useMutation({
    mutationFn: () => {
      const dims = [box.l, box.w, box.h].map((v) => Number(v));
      return api.listings.quote(listingId, {
        offer_price_eur: offerEur > 0 ? offerEur : null,
        weight_kg: weight ? Number(weight) : null,
        kind,
        package_cm: dims.every((v) => Number.isFinite(v) && v > 0) ? dims : null,
      });
    },
    onSuccess: (q) => {
      setQuote(q);
      toast("Shipping cost updated", "success");
    },
    onError: (err: Error) => toast(err.message, "error"),
  });

  const negotiationMutation = useMutation({
    mutationFn: () =>
      api.listings.negotiate(listingId, {
        tone,
        offer_price_eur: offerEur > 0 ? offerEur : null,
      }),
    onSuccess: (data) => {
      setMessageText(data.message_fr);
      setMessageDirty(true);
      toast("AI message generated", "success");
    },
    onError: (err: Error) => toast(err.message, "error"),
  });

  const images = useMemo(
    () => (listing?.images || []).map(imageUrl).filter(Boolean) as string[],
    [listing],
  );

  // Live zero-latency economics calculation driven by the Offer Slider
  const baseCost = quote?.landed_cost || listing?.landed_cost;
  const fxRate = baseCost?.parallel_rate || settings?.eur_dzd_parallel || 280;
  const shippingEur = Number(baseCost?.shipping?.total_eur ?? 0);
  const transferEur = Number(baseCost?.transfer_fee_eur ?? settings?.transfer_fee_eur ?? 0);
  const haircutPct =
    listing?.ai_verdict?.numbers?.resale_haircut_pct ?? settings?.resale_haircut_pct ?? 10;

  const askEur = listing?.price_eur ?? 0;
  const sliderMin = askEur > 0 ? Math.max(20, Math.floor((askEur * 0.55) / 5) * 5) : 0;
  const sliderMax = askEur > 0 ? Math.ceil(askEur / 5) * 5 : 500;
  const effectiveOffer = offerEur > 0 ? offerEur : askEur;

  const landedEur = Math.round((effectiveOffer + shippingEur + transferEur) * 100) / 100;
  const landedDzd = Math.round(landedEur * fxRate);
  const dzMedianDzd = listing?.dz_price_median_dzd ?? null;
  const dzGrossEur = dzMedianDzd !== null ? dzMedianDzd / fxRate : null;
  const dzNetEur = dzGrossEur !== null ? dzGrossEur * (1 - haircutPct / 100) : null;
  const dzNetDzd = dzNetEur !== null ? Math.round(dzNetEur * fxRate) : null;
  const liveProfitEur = dzNetEur !== null ? dzNetEur - landedEur : null;
  const liveProfitDzd = liveProfitEur !== null ? Math.round(liveProfitEur * fxRate) : null;
  const liveRoiPct = liveProfitEur !== null && landedEur > 0 ? (liveProfitEur / landedEur) * 100 : null;

  const liveVerdictLabel =
    listing?.ai_verdict_label ??
    (liveRoiPct !== null
      ? liveRoiPct >= 30
        ? "great"
        : liveRoiPct >= 15
          ? "good"
          : liveRoiPct >= 5
            ? "fair"
            : "skip"
      : null);

  if (isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-12 w-full" />
        <div className="grid gap-5 lg:grid-cols-12">
          <div className="space-y-4 lg:col-span-7">
            <Skeleton className="h-96" />
            <Skeleton className="h-36" />
          </div>
          <div className="space-y-4 lg:col-span-5">
            <Skeleton className="h-44" />
            <Skeleton className="h-64" />
          </div>
        </div>
      </div>
    );
  }

  if (isError || !listing) {
    return (
      <Card>
        <div className="p-10 text-center text-sm text-ink-muted">
          Could not load this listing. {error instanceof Error ? error.message : ""}
        </div>
      </Card>
    );
  }

  const specs = listing.specs || {};
  const publishedAge = parseAgeHours(listing.first_publication_date || listing.first_seen_at);
  const nonPositiveFlags = (listing.risk_flags || []).filter((f) => !f.includes("positive"));
  const positiveFlags = (listing.risk_flags || []).filter((f) => f.includes("positive"));

  // Smart summary bar overlaid on photo stage
  const visionHighlights: string[] = [];
  if (nonPositiveFlags.some((f) => f.toLowerCase().includes("qwerty"))) {
    visionHighlights.push("QWERTY layout");
  } else if (specs.cpu || specs.brand) {
    visionHighlights.push("AZERTY (check photo)");
  }
  if (nonPositiveFlags.some((f) => f.toLowerCase().includes("charger"))) {
    visionHighlights.push("No charger noted");
  } else {
    visionHighlights.push("Charger unflagged");
  }
  if (listing.ship_ok === "yes") visionHighlights.push("Delivery ✓");
  else if (listing.ship_ok === "no") visionHighlights.push("Pickup only");

  // Waterfall bar widths
  const maxBarValue = Math.max(landedEur || 1, dzNetEur || 1, 1);
  const offerBarPct = Math.max(4, Math.min(100, (effectiveOffer / maxBarValue) * 100));
  const shipBarPct = Math.max(2, Math.min(100 - offerBarPct, ((shippingEur + transferEur) / maxBarValue) * 100));
  const resaleBarPct = dzNetEur !== null ? Math.max(4, Math.min(100, (dzNetEur / maxBarValue) * 100)) : 0;

  const currentStageIdx = PIPELINE_STEPS.findIndex((s) => s.key === listing.pipeline_status);

  function handleCopyAndOpen() {
    navigator.clipboard?.writeText(messageText).catch(() => {});
    toast("French offer copied! Opening Leboncoin…", "success");
    if (listing?.url) {
      window.open(listing.url, "_blank", "noopener,noreferrer");
    }
  }

  return (
    <div className="space-y-4">
      {/* Top Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-3">
        <div className="flex min-w-0 flex-1 items-start gap-2.5">
          <Button size="sm" variant="ghost" onClick={() => navigate(-1)} title="Go back">
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="truncate text-lg font-bold tracking-tight text-ink">{listing.subject}</h1>
              {listing.is_active && !listing.gone_at ? (
                <span className="font-mono-num inline-flex items-center gap-1 rounded-full border border-success-border bg-success-bg px-2 py-0.5 text-[10px] font-semibold text-success-ink">
                  {publishedAge !== null ? `Published ${ageLabel(publishedAge)} · ` : ""}Still Online ✓
                </span>
              ) : (
                <span className="font-mono-num inline-flex items-center rounded-full border border-danger-border bg-danger-bg px-2 py-0.5 text-[10px] font-semibold text-danger-ink">
                  Gone / Sold
                </span>
              )}
            </div>
            <p className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-ink-muted">
              <span className="font-mono-num font-semibold text-ink">{eur(listing.price_eur)}</span>
              {listing.city ? <span>· {listing.city}</span> : null}
              <span>· {listing.is_pro ? "Pro seller" : "Private seller"}</span>
              {listing.repost_count > 0 ? <span>· Reposted {listing.repost_count}×</span> : null}
            </p>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <Button
            size="sm"
            variant="secondary"
            disabled={recheckMutation.isPending}
            onClick={() => recheckMutation.mutate()}
            title="Check if ad is still online on Leboncoin"
          >
            <RefreshCw className={cn("h-3.5 w-3.5", recheckMutation.isPending && "animate-spin")} />
            <span className="hidden sm:inline">Recheck</span>
          </Button>
          <Button
            size="sm"
            variant="secondary"
            className={cn(listing.is_favorite && "border-warning-border bg-warning-bg text-warning-ink")}
            disabled={favMutation.isPending}
            onClick={() => favMutation.mutate()}
            title="Toggle favorite"
          >
            <Star className={cn("h-3.5 w-3.5", listing.is_favorite && "fill-current")} />
          </Button>
          <a href={listing.url} target="_blank" rel="noreferrer">
            <Button size="sm" variant="primary">
              <span>Open on Leboncoin</span>
              <ExternalLink className="h-3.5 w-3.5" />
            </Button>
          </a>
        </div>
      </div>

      {/* 12-Column War-Room Layout */}
      <div className="grid gap-5 lg:grid-cols-12">
        {/* LEFT COLUMN (60%): Visual Proof & Economics */}
        <div className="space-y-5 lg:col-span-7">
          {/* Photo Stage */}
          <Card className="overflow-hidden">
            <div className="group relative aspect-video bg-surface-inset">
              {images[activeImage] ? (
                <button
                  type="button"
                  onClick={() => setLightboxOpen(true)}
                  className="block h-full w-full cursor-zoom-in"
                >
                  <img
                    src={images[activeImage]}
                    alt={listing.subject}
                    referrerPolicy="no-referrer"
                    className="h-full w-full object-contain"
                  />
                </button>
              ) : (
                <div className="flex h-full items-center justify-center text-sm text-ink-faint">
                  No photos available
                </div>
              )}

              {images.length > 1 ? (
                <>
                  <button
                    type="button"
                    onClick={() => setActiveImage((i) => (i - 1 + images.length) % images.length)}
                    className="absolute left-3 top-1/2 flex h-9 w-9 -translate-y-1/2 items-center justify-center rounded-full border border-white/15 bg-black/60 text-white backdrop-blur-sm transition-opacity hover:bg-black/80"
                    aria-label="Previous photo"
                  >
                    <ChevronLeft className="h-4 w-4" />
                  </button>
                  <button
                    type="button"
                    onClick={() => setActiveImage((i) => (i + 1) % images.length)}
                    className="absolute right-3 top-1/2 flex h-9 w-9 -translate-y-1/2 items-center justify-center rounded-full border border-white/15 bg-black/60 text-white backdrop-blur-sm transition-opacity hover:bg-black/80"
                    aria-label="Next photo"
                  >
                    <ChevronRight className="h-4 w-4" />
                  </button>
                </>
              ) : null}

              {/* Smart Quick-Check Overlay */}
              <div className="pointer-events-none absolute bottom-3 left-3 flex max-w-[90%] items-center gap-2 rounded-lg border border-white/15 bg-[#0b0e14]/85 px-3 py-1.5 text-[11px] text-slate-200 backdrop-blur-md">
                <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-primary" />
                <span className="truncate font-medium">
                  Quick Check: {visionHighlights.join(" · ")}
                </span>
              </div>

              {images.length > 0 ? (
                <span className="font-mono-num absolute bottom-3 right-3 rounded-md border border-white/10 bg-[#0b0e14]/80 px-2 py-1 text-[10px] text-slate-200 backdrop-blur-sm">
                  {activeImage + 1} / {images.length}
                </span>
              ) : null}
            </div>

            {images.length > 1 ? (
              <div className="flex gap-2 overflow-x-auto border-t border-border-subtle bg-surface-sunken p-2.5">
                {images.map((img, idx) => (
                  <button
                    key={`${img}-${idx}`}
                    type="button"
                    onClick={() => setActiveImage(idx)}
                    className={cn(
                      "h-14 w-20 shrink-0 overflow-hidden rounded-lg border transition-all",
                      idx === activeImage
                        ? "border-primary ring-2 ring-primary/35"
                        : "border-border opacity-70 hover:opacity-100",
                    )}
                  >
                    <img src={img} alt="" referrerPolicy="no-referrer" className="h-full w-full object-cover" />
                  </button>
                ))}
              </div>
            ) : null}
          </Card>

          {/* Visual Profit Waterfall */}
          <Card className="p-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold text-ink">Visual Profit Waterfall</h2>
                <p className="text-[11px] text-ink-muted">
                  Live comparison at your <span className="font-mono-num font-semibold text-ink">{eur(effectiveOffer)}</span> offer ·{" "}
                  1 € = <span className="font-mono-num">{fxRate} DA</span>
                </p>
              </div>
              {liveProfitEur !== null ? (
                <div
                  className={cn(
                    "rounded-xl border px-3.5 py-2 text-right",
                    liveProfitEur >= 0
                      ? "border-success-border bg-success-bg"
                      : "border-danger-border bg-danger-bg",
                  )}
                >
                  <p
                    className={cn(
                      "font-mono-num text-sm font-bold",
                      liveProfitEur >= 0 ? "text-success-ink" : "text-danger-ink",
                    )}
                  >
                    {liveProfitEur >= 0 ? "+" : "−"}
                    {eur(Math.abs(liveProfitEur))} Net Profit
                    {liveRoiPct !== null ? ` (${Math.round(liveRoiPct)}% ROI)` : ""}
                  </p>
                  <p className="font-mono-num text-[11px] text-ink-muted">
                    {liveProfitDzd !== null && liveProfitDzd >= 0 ? "+" : ""}
                    {liveProfitDzd !== null ? dzd(liveProfitDzd) : "—"} net margin
                  </p>
                </div>
              ) : (
                <Badge className="text-[11px]">Add DZ price to unlock profit bar</Badge>
              )}
            </div>

            <div className="mt-4 space-y-3">
              {/* Cost Bar */}
              <div className="space-y-1.5">
                <div className="flex h-9 w-full overflow-hidden rounded-lg bg-surface-sunken p-0.5">
                  <div
                    className="font-mono-num flex items-center justify-center rounded-l-md bg-slate-700 px-2 text-[11px] font-semibold text-slate-100 transition-all duration-150"
                    style={{ width: `${offerBarPct}%` }}
                  >
                    <span className="truncate">Offer {eur(effectiveOffer)}</span>
                  </div>
                  <div
                    className="font-mono-num ml-0.5 flex items-center justify-center rounded-r-md bg-amber-600/80 px-1.5 text-[10px] font-semibold text-amber-50 transition-all duration-150"
                    style={{ width: `${shipBarPct}%` }}
                    title={`Porsay shipping ${eur(shippingEur, 2)}${transferEur > 0 ? ` + transfer ${eur(transferEur, 2)}` : ""}`}
                  >
                    <span className="truncate">+{eur(shippingEur + transferEur)}</span>
                  </div>
                </div>
                <div className="flex items-center justify-between text-[11px] text-ink-muted">
                  <span>
                    Offer <b className="font-mono-num text-ink-secondary">{eur(effectiveOffer)}</b> + Porsay{" "}
                    <b className="font-mono-num text-warning-ink">{eur(shippingEur, 2)}</b>
                    {transferEur > 0 ? ` + Fee ${eur(transferEur, 2)}` : ""}
                  </span>
                  <span className="font-mono-num font-semibold text-ink">
                    Landed: {eur(landedEur, 2)} ({dzd(landedDzd)})
                  </span>
                </div>
              </div>

              {/* Resale Bar */}
              {dzNetEur !== null && dzNetDzd !== null ? (
                <div className="space-y-1.5">
                  <div className="flex h-9 w-full overflow-hidden rounded-lg bg-surface-sunken p-0.5">
                    <div
                      className="font-mono-num flex items-center justify-center rounded-md bg-primary px-3 text-[11px] font-bold text-on-primary transition-all duration-150"
                      style={{ width: `${resaleBarPct}%` }}
                    >
                      <span className="truncate">
                        Algeria Resale Net: {eur(dzNetEur)} ({dzd(dzNetDzd)})
                      </span>
                    </div>
                  </div>
                  <div className="flex items-center justify-between text-[11px] text-ink-muted">
                    <span>
                      DZ median {dzd(dzMedianDzd)} minus {haircutPct}% realistic resale haircut
                    </span>
                    {listing.dz_confidence ? (
                      <span className="font-mono-num uppercase text-ink-label">
                        {listing.dz_confidence} confidence
                      </span>
                    ) : null}
                  </div>
                </div>
              ) : null}
            </div>
          </Card>

          {/* Hardware Specifications Grid */}
          <Card>
            <CardHeader
              title="Hardware Specifications"
              subtitle="Green dot = verified attribute/regex · Amber = inferred"
            />
            <div className="grid grid-cols-2 gap-px bg-border-subtle sm:grid-cols-3">
              {[
                ["CPU", specs.cpu, listing.spec_confidence?.cpu],
                ["GPU", specs.gpu, listing.spec_confidence?.gpu],
                ["RAM", specs.ram_gb ? `${specs.ram_gb} GB` : null, listing.spec_confidence?.ram_gb],
                [
                  "Storage",
                  specs.storage_gb
                    ? specs.storage_gb >= 1000
                      ? `${specs.storage_gb / 1000} TB`
                      : `${specs.storage_gb} GB`
                    : null,
                  listing.spec_confidence?.storage_gb,
                ],
                ["Screen", specs.screen_inches ? `${specs.screen_inches}"` : null, listing.spec_confidence?.screen_inches],
                ["Brand", specs.brand || listing.brand, listing.spec_confidence?.brand],
                ["Condition", conditionLabel(specs.condition || listing.condition), listing.spec_confidence?.condition],
                [
                  "Shipping",
                  listing.ship_ok === "yes" ? "Delivery ✓" : listing.ship_ok === "no" ? "Pickup only" : "Unknown",
                  listing.ship_ok === "yes" ? "high" : listing.ship_ok === "no" ? "medium" : null,
                ],
                ["Seller", listing.is_pro ? "Pro" : "Private", "high"],
              ].map(([label, value, conf]) => (
                <div key={String(label)} className="bg-surface p-3.5">
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="text-[10px] font-medium uppercase tracking-wider text-ink-faint">
                      {label}
                    </span>
                    <span className={cn("h-2 w-2 rounded-full", confDotClass(conf as string))} />
                  </div>
                  <p className="font-mono-num mt-1 truncate text-xs font-semibold text-ink">
                    {value ? String(value) : "—"}
                  </p>
                </div>
              ))}
            </div>
            {listing.ai_description ? (
              <div className="border-t border-border-subtle px-4 py-3 text-xs text-ink-secondary">
                <p>{listing.ai_description}</p>
              </div>
            ) : null}
          </Card>

          {/* Description */}
          <Card>
            <CardHeader title="Seller Description" subtitle={listing.city ? `Located in ${listing.city}` : undefined} />
            <p className="whitespace-pre-wrap p-4 text-sm leading-relaxed text-ink-secondary">
              {listing.description || "No description provided."}
            </p>
          </Card>

          {/* Price History Chart */}
          {listing.price_history.length > 1 ? (
            <Card>
              <CardHeader title="Price History" subtitle="Observed prices across scans" />
              <div className="h-48 p-3">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart
                    data={listing.price_history.map((point) => ({
                      date: dateShort(point.observed_at),
                      price: point.price_eur,
                    }))}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.14)" />
                    <XAxis dataKey="date" tick={{ fontSize: 10, fill: "#8b9bb4" }} />
                    <YAxis tick={{ fontSize: 10, fill: "#8b9bb4" }} width={48} />
                    <Tooltip
                      contentStyle={{
                        background: "#131822",
                        border: "1px solid rgba(148,163,184,0.22)",
                        borderRadius: "8px",
                        fontSize: "12px",
                      }}
                      formatter={(val: number) => eur(val)}
                    />
                    <Line
                      type="monotone"
                      dataKey="price"
                      className="chart-line"
                      stroke="#10b981"
                      strokeWidth={2}
                      dot={{ r: 3, fill: "#10b981" }}
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </Card>
          ) : null}
        </div>

        {/* RIGHT STICKY ACTION DRAWER (40%) */}
        <div className="space-y-4 self-start lg:sticky lg:top-20 lg:col-span-5">
          {/* 1. Verdict & DZ Market Card */}
          <Card
            className={cn(
              "p-4 transition-colors",
              liveVerdictLabel ? VERDICT_BOX[liveVerdictLabel] : "border-border",
            )}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span
                  className={cn(
                    "font-mono-num rounded-md border px-2 py-0.5 text-[11px] font-bold uppercase tracking-wider",
                    liveVerdictLabel ? VERDICT_BADGE[liveVerdictLabel] : "border-border bg-surface-muted text-ink-muted",
                  )}
                >
                  {liveVerdictLabel ? `${liveVerdictLabel} DEAL` : "UNPRICED"}
                </span>
                {listing.ai_verdict?.max_buy_price_eur ? (
                  <span className="font-mono-num text-xs font-semibold text-ink">
                    Max Buy {eur(listing.ai_verdict.max_buy_price_eur)}
                  </span>
                ) : null}
              </div>

              <div className="flex items-center gap-1.5">
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={dzMutation.isPending}
                  onClick={() => dzMutation.mutate()}
                  title="Refresh Algerian market price"
                >
                  <RefreshCw className={cn("h-3.5 w-3.5", dzMutation.isPending && "animate-spin")} />
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={verdictMutation.isPending}
                  onClick={() => verdictMutation.mutate()}
                >
                  <Sparkles className="h-3.5 w-3.5 text-primary" />
                  <span>{verdictMutation.isPending ? "…" : "AI Verdict"}</span>
                </Button>
              </div>
            </div>

            {listing.ai_verdict?.opinion ? (
              <p className="mt-2.5 text-xs leading-relaxed text-ink-secondary">
                {listing.ai_verdict.opinion}
              </p>
            ) : dzMedianDzd ? (
              <p className="mt-2.5 text-xs text-ink-secondary">
                DZ range <b className="font-mono-num text-ink">{dzd(listing.dz_price_low_dzd)}</b> –{" "}
                <b className="font-mono-num text-ink">{dzd(listing.dz_price_high_dzd)}</b> (median{" "}
                <b className="font-mono-num text-ink">{dzd(dzMedianDzd)}</b>).
              </p>
            ) : (
              <p className="mt-2.5 text-xs text-ink-muted">
                {listing.dz_error || "No Algerian price found yet. Click refresh or enter your own price below."}
              </p>
            )}

            {listing.screen_skip ? (
              <p className="mt-2 flex items-center gap-1.5 text-xs font-medium text-danger-ink">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                Rejected: {listing.screen_skip}
              </p>
            ) : null}

            {(listing.ai_verdict?.risks?.length || nonPositiveFlags.length) ? (
              <ul className="mt-2.5 space-y-1 text-[11px] text-warning-ink">
                {[...(listing.ai_verdict?.risks || []), ...nonPositiveFlags].slice(0, 4).map((risk) => (
                  <li key={risk} className="flex items-start gap-1.5">
                    <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-warning-ink" />
                    <span>{risk}</span>
                  </li>
                ))}
              </ul>
            ) : null}

            {positiveFlags.length > 0 ? (
              <p className="mt-2 text-[11px] text-success-ink">✓ {positiveFlags.join(" · ")}</p>
            ) : null}

            {/* Collapsible manual DZ price */}
            <div className="mt-3 border-t border-border/60 pt-2">
              <button
                type="button"
                onClick={() => setShowManualPrice((v) => !v)}
                className="flex w-full items-center justify-between text-[11px] font-medium text-ink-muted hover:text-ink"
              >
                <span>Set my own Algerian price (overrides AI)</span>
                {showManualPrice ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              </button>
              {showManualPrice ? (
                <div className="mt-2 flex items-center gap-2">
                  <Input
                    type="number"
                    className="font-mono-num h-8 text-xs"
                    value={myPrice}
                    onChange={(e) => setMyPrice(e.target.value)}
                    placeholder={dzMedianDzd ? String(Math.round(dzMedianDzd)) : "e.g. 165000"}
                  />
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={!myPrice || myPriceMutation.isPending}
                    onClick={() => myPriceMutation.mutate()}
                  >
                    Save DA
                  </Button>
                </div>
              ) : null}
            </div>
          </Card>

          {/* 2. Interactive Offer Calculator Slider */}
          <Card className="p-4">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-ink">Offer Calculator</h2>
              <div className="flex items-center gap-1.5">
                <Input
                  type="number"
                  className="font-mono-num h-7 w-24 px-2 py-1 text-right text-xs font-bold text-primary"
                  value={offerEur || ""}
                  onChange={(e) => setOfferEur(Math.max(0, Number(e.target.value) || 0))}
                />
                <span className="font-mono-num text-xs text-ink-muted">€</span>
              </div>
            </div>

            {askEur > 0 ? (
              <div className="mt-3 space-y-2">
                <input
                  type="range"
                  className="sniper-slider"
                  min={sliderMin}
                  max={sliderMax}
                  step={5}
                  value={Math.min(sliderMax, Math.max(sliderMin, effectiveOffer))}
                  onChange={(e) => setOfferEur(Number(e.target.value))}
                />
                <div className="font-mono-num flex justify-between text-[10px] text-ink-faint">
                  <span>{eur(sliderMin)}</span>
                  <span className="font-semibold text-primary">{eur(effectiveOffer)}</span>
                  <span>{eur(sliderMax)}</span>
                </div>
              </div>
            ) : null}

            <div className="mt-3 flex items-baseline justify-between gap-2 rounded-lg border border-border-subtle bg-surface-sunken px-3 py-2.5">
              <div>
                <p className="text-[10px] uppercase tracking-wider text-ink-faint">Target Offer Landed</p>
                <p className="font-mono-num text-sm font-semibold text-ink">
                  {eur(landedEur)} <span className="text-[11px] text-ink-muted">({dzd(landedDzd)})</span>
                </p>
              </div>
              {liveProfitEur !== null ? (
                <div className="text-right">
                  <p
                    className={cn(
                      "font-mono-num text-sm font-bold",
                      liveProfitEur >= 0 ? "text-success-ink" : "text-danger-ink",
                    )}
                  >
                    {liveProfitEur >= 0 ? "+" : "−"}
                    {eur(Math.abs(liveProfitEur))}
                  </p>
                  <p className="font-mono-num text-[10px] text-ink-muted">
                    {liveProfitDzd !== null && liveProfitDzd >= 0 ? "+" : ""}
                    {liveProfitDzd !== null ? dzd(liveProfitDzd) : ""}
                    {liveRoiPct !== null ? ` · ${Math.round(liveRoiPct)}% ROI` : ""}
                  </p>
                </div>
              ) : null}
            </div>

            {/* Collapsible Shipping / Box override */}
            <div className="mt-3 border-t border-border-subtle pt-2">
              <button
                type="button"
                onClick={() => setShowShippingOverride((v) => !v)}
                className="flex w-full items-center justify-between text-[11px] font-medium text-ink-muted hover:text-ink"
              >
                <span className="inline-flex items-center gap-1.5">
                  <Calculator className="h-3 w-3" /> Shipping / Box override ({eur(shippingEur, 2)})
                </span>
                {showShippingOverride ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              </button>
              {showShippingOverride ? (
                <div className="mt-2.5 space-y-2.5">
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <Label>Item type</Label>
                      <Select
                        className="h-8 py-1 text-xs"
                        value={kind}
                        onChange={(e) => setKind(e.target.value as typeof kind)}
                      >
                        <option value="laptop">Laptop</option>
                        <option value="gpu">GPU</option>
                        <option value="custom">Custom</option>
                      </Select>
                    </div>
                    <div>
                      <Label>Weight (kg)</Label>
                      <Input
                        className="h-8 text-xs"
                        type="number"
                        step={0.1}
                        placeholder="auto"
                        value={weight}
                        onChange={(e) => setWeight(e.target.value)}
                      />
                    </div>
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    <div>
                      <Label>L (cm)</Label>
                      <Input
                        className="h-8 text-xs"
                        type="number"
                        value={box.l}
                        onChange={(e) => setBox((b) => ({ ...b, l: e.target.value }))}
                      />
                    </div>
                    <div>
                      <Label>W (cm)</Label>
                      <Input
                        className="h-8 text-xs"
                        type="number"
                        value={box.w}
                        onChange={(e) => setBox((b) => ({ ...b, w: e.target.value }))}
                      />
                    </div>
                    <div>
                      <Label>H (cm)</Label>
                      <Input
                        className="h-8 text-xs"
                        type="number"
                        value={box.h}
                        onChange={(e) => setBox((b) => ({ ...b, h: e.target.value }))}
                      />
                    </div>
                  </div>
                  <Button
                    size="sm"
                    variant="secondary"
                    className="w-full"
                    disabled={quoteMutation.isPending}
                    onClick={() => quoteMutation.mutate()}
                  >
                    {quoteMutation.isPending ? "Calculating…" : "Recalculate Porsay Quote"}
                  </Button>
                </div>
              ) : null}
            </div>
          </Card>

          {/* 3. 1-Click French Negotiation Studio */}
          <Card className="p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-ink">1-Click French Negotiation Studio</h2>
              <button
                type="button"
                disabled={negotiationMutation.isPending}
                onClick={() => negotiationMutation.mutate()}
                className="inline-flex items-center gap-1 rounded-md border border-primary/25 bg-primary/10 px-2 py-1 text-[10px] font-semibold text-primary transition-colors hover:bg-primary/20 disabled:opacity-50"
              >
                <Sparkles className="h-3 w-3" />
                {negotiationMutation.isPending ? "Writing…" : "AI Rewrite"}
              </button>
            </div>

            <div className="mt-2.5 flex items-center gap-1.5">
              {(
                [
                  { id: "direct", label: "Direct" },
                  { id: "friendly", label: "Friendly" },
                  { id: "firm", label: "Quick Buy" },
                ] as const
              ).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    setTone(item.id);
                    setMessageDirty(false);
                  }}
                  className={cn(
                    "rounded-full border px-3 py-1 text-[11px] font-semibold transition-colors",
                    tone === item.id
                      ? "border-primary bg-primary text-on-primary"
                      : "border-border-control bg-surface-muted/70 text-ink-muted hover:text-ink",
                  )}
                >
                  {item.label}
                </button>
              ))}
            </div>

            <Textarea
              className="mt-3 min-h-24 text-xs leading-relaxed"
              value={messageText}
              onChange={(e) => {
                setMessageText(e.target.value);
                setMessageDirty(true);
              }}
            />

            <div className="mt-3 flex gap-2">
              <Button
                variant="primary"
                className="flex-1"
                onClick={handleCopyAndOpen}
              >
                <Copy className="h-3.5 w-3.5" />
                <span>Copy Message &amp; Open Leboncoin</span>
                <ExternalLink className="h-3.5 w-3.5" />
              </Button>
            </div>
          </Card>

          {/* 4. 4-Stage Pipeline Stepper */}
          <Card className="p-4">
            <div className="flex items-center justify-between gap-2">
              <div className="grid flex-1 grid-cols-4 gap-1">
                {PIPELINE_STEPS.map((step, idx) => {
                  const isActive = listing.pipeline_status === step.key;
                  const isDone = currentStageIdx > idx;
                  return (
                    <button
                      key={step.key}
                      type="button"
                      disabled={pipelineMutation.isPending}
                      onClick={() => pipelineMutation.mutate(isActive ? "" : step.key)}
                      className="group flex flex-col items-center gap-1.5"
                    >
                      <span
                        className={cn(
                          "flex h-6 w-6 items-center justify-center rounded-full border text-[10px] font-bold transition-colors",
                          isActive
                            ? "border-primary bg-primary text-on-primary shadow-[0_0_10px_rgba(16,185,129,0.6)]"
                            : isDone
                              ? "border-primary/60 bg-primary/20 text-primary"
                              : "border-border-control bg-surface-muted text-ink-faint group-hover:border-border-strong group-hover:text-ink",
                        )}
                      >
                        {isDone ? <Check className="h-3 w-3" /> : idx + 1}
                      </span>
                      <span
                        className={cn(
                          "text-[10px] font-medium",
                          isActive || isDone ? "text-ink" : "text-ink-faint group-hover:text-ink-secondary",
                        )}
                      >
                        {step.label}
                      </span>
                    </button>
                  );
                })}
              </div>
              <Button
                size="sm"
                variant={listing.pipeline_status === "skipped" ? "danger" : "ghost"}
                onClick={() =>
                  pipelineMutation.mutate(listing.pipeline_status === "skipped" ? "" : "skipped")
                }
                title="Skip this deal"
              >
                {listing.pipeline_status === "skipped" ? "Skipped" : "Skip"}
              </Button>
            </div>
          </Card>
        </div>
      </div>

      {/* Fullscreen Lightbox */}
      {lightboxOpen && images[activeImage] ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/90 p-4 backdrop-blur-sm"
          onClick={() => setLightboxOpen(false)}
        >
          <button
            type="button"
            className="absolute right-4 top-4 flex h-10 w-10 items-center justify-center rounded-full border border-white/20 bg-black/60 text-white hover:bg-black/90"
            onClick={() => setLightboxOpen(false)}
            aria-label="Close lightbox"
          >
            <X className="h-5 w-5" />
          </button>
          <img
            src={images[activeImage]}
            alt={listing.subject}
            referrerPolicy="no-referrer"
            className="max-h-[90vh] max-w-[92vw] rounded-lg object-contain"
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      ) : null}
    </div>
  );
}
