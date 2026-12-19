import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Eye, Save } from "lucide-react";
import { api, type SearchInput } from "../lib/api";
import { toast } from "../lib/toast";
import { Button, Card, CardHeader, Input, Label, Select, Skeleton, Switch } from "../components/ui";

const EMPTY: SearchInput = {
  name: "",
  keyword: "pc portable",
  cpu: "",
  cpu_family: "",
  ram_min: null,
  storage_min: null,
  gpu: "",
  screen_min: null,
  screen_max: null,
  price_min: null,
  price_max: null,
  brand: "",
  condition: "",
  location: "",
  shipping_available: false,
  include_missing_specs: true,
  category: "informatique/ordinateurs",
  tier: "standard",
  owner_type: "",
  auto_check_enabled: true,
  interval: "1h",
  kind: "laptop",
  notify_telegram: true,
  target_min_eur: null,
  target_max_eur: null,
  nego_discount_pct: 15,
  near_margin_pct: 15,
};

function toNumber(value: string): number | null {
  if (value.trim() === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

export default function SearchForm() {
  const { id } = useParams();
  const editing = Boolean(id);
  const searchId = id ? Number(id) : null;
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [form, setForm] = useState<SearchInput>(EMPTY);
  const [showPreview, setShowPreview] = useState(false);

  const existing = useQuery({
    queryKey: ["search", searchId],
    queryFn: () => api.searches.get(searchId as number),
    enabled: editing,
  });

  useEffect(() => {
    if (existing.data) {
      const { id: _id, created_at, updated_at, last_run_at, last_run_status, last_cycle_slot, last_seen_pub_at, result_count, ...rest } = existing.data;
      void _id;
      void created_at;
      void updated_at;
      void last_run_at;
      void last_run_status;
      void last_cycle_slot;
      void last_seen_pub_at;
      void result_count;
      const allowed = ["5m", "10m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "daily"];
      const interval = allowed.includes(rest.interval) ? rest.interval : "1h";
      setForm({
        ...rest,
        interval,
        tier: rest.tier === "sniper" ? "sniper" : "standard",
        owner_type: (rest.owner_type === "private" || rest.owner_type === "pro" ? rest.owner_type : ""),
        category: "informatique/ordinateurs",
        keyword: "pc portable",
        location: "",
      });
    }
  }, [existing.data]);

  const preview = useQuery({
    queryKey: ["preview", searchId],
    queryFn: () => api.searches.preview(searchId as number),
    enabled: Boolean(searchId) && showPreview,
  });

  const saveMutation = useMutation({
    mutationFn: (payload: SearchInput) =>
      searchId ? api.searches.update(searchId, payload) : api.searches.create(payload),
    onSuccess: (saved) => {
      queryClient.invalidateQueries({ queryKey: ["searches"] });
      queryClient.invalidateQueries({ queryKey: ["search", saved.id] });
      queryClient.invalidateQueries({ queryKey: ["live"] });
      toast(editing ? "Search updated" : "Search created — initial scan started", "success");
      navigate(editing ? `/searches/${saved.id}/results` : "/searches");
    },
    onError: (error) => toast(error instanceof Error ? error.message : "Save failed", "error"),
  });

  function set<K extends keyof SearchInput>(key: K, value: SearchInput[K]) {
    setForm((current) => ({ ...current, [key]: value }));
  }

  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!form.name.trim()) {
      toast("Give the search a name", "error");
      return;
    }
    saveMutation.mutate(form);
  }

  if (editing && existing.isLoading) {
    return (
      <div className="space-y-3">
        <Skeleton className="h-10 w-40" />
        <Skeleton className="h-96" />
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Link to="/searches">
            <Button type="button" size="sm" variant="ghost">
              <ArrowLeft className="h-4 w-4" />
            </Button>
          </Link>
          <div>
            <h1 className="text-xl font-semibold">{editing ? "Edit search" : "New search"}</h1>
            <p className="text-xs text-ink-muted">Tell it what to hunt. Only the name is required: the more you fill in, the fewer irrelevant ads.</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {searchId ? (
            <Button type="button" size="sm" variant="secondary" onClick={() => setShowPreview((value) => !value)}>
              <Eye className="h-4 w-4" /> {showPreview ? "Hide queries" : "Preview queries"}
            </Button>
          ) : null}
          <Button type="submit" size="sm" variant="primary" disabled={saveMutation.isPending}>
            <Save className="h-4 w-4" /> {saveMutation.isPending ? "Saving…" : "Save"}
          </Button>
        </div>
      </div>

      {showPreview && searchId ? (
        <Card>
          <CardHeader title="Generated queries" subtitle="Exact French text sent to Leboncoin" />
          {preview.isLoading ? (
            <Skeleton className="m-4 h-16" />
          ) : (
            <ul className="divide-y divide-border-subtle">
              {(preview.data?.queries || []).map((query, index) => (
                <li key={index} className="flex items-center justify-between gap-3 px-4 py-2 text-xs">
                  <code className="break-all">{query}</code>
                  <a
                    className="shrink-0 text-link hover:underline"
                    href={preview.data?.leboncoin_urls[index]}
                    target="_blank"
                    rel="noreferrer"
                  >
                    open
                  </a>
                </li>
              ))}
            </ul>
          )}
        </Card>
      ) : null}

      <Card>
        <CardHeader title="Basics" />
        <div className="grid gap-4 p-4 sm:grid-cols-2">
          <div>
            <Label htmlFor="name">Name *</Label>
            <Input id="name" value={form.name} onChange={(event) => set("name", event.target.value)} placeholder="i5 16GB under 500 €" />
          </div>
          <div>
            <Label htmlFor="kind">What are you hunting?</Label>
            <Select id="kind" value={form.kind} onChange={(event) => set("kind", event.target.value as "laptop" | "gpu")}>
              <option value="laptop">Laptops / PCs</option>
              <option value="gpu">Graphics cards (GPU)</option>
            </Select>
            {form.kind === "gpu" ? (
              <p className="mt-1 text-[11px] text-ink-muted">Card searches use the GPU model (e.g. RTX 3060), brand and price. If the GPU box is empty, a model written in the name (like "rtx 3080") is used, and other cards are ignored.</p>
            ) : null}
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader title="Hardware" subtitle="Matched against extracted specs" />
        <div className="grid gap-4 p-4 sm:grid-cols-2 lg:grid-cols-3">
          <div>
            <Label htmlFor="cpu">CPU (exact)</Label>
            <Input id="cpu" value={form.cpu} onChange={(event) => set("cpu", event.target.value)} placeholder="i7-11800h" />
          </div>
          <div>
            <Label htmlFor="cpu_family">CPU brand</Label>
            <Select id="cpu_family" value={form.cpu_family} onChange={(event) => set("cpu_family", event.target.value)}>
              <option value="">Any</option>
              <option value="intel">Intel</option>
              <option value="ryzen">Ryzen (AMD)</option>
              <option value="apple">Apple (M chips)</option>
              <option value="snapdragon">Snapdragon (ARM)</option>
            </Select>
          </div>
          <div>
            <Label htmlFor="gpu">GPU</Label>
            <Input id="gpu" value={form.gpu} onChange={(event) => set("gpu", event.target.value)} placeholder="RTX 3060" />
          </div>
          <div>
            <Label htmlFor="ram_min">RAM min (GB)</Label>
            <Input id="ram_min" type="number" min={0} value={form.ram_min ?? ""} onChange={(event) => set("ram_min", toNumber(event.target.value))} />
          </div>
          <div>
            <Label htmlFor="storage_min">Storage min (GB)</Label>
            <Input id="storage_min" type="number" min={0} step={128} value={form.storage_min ?? ""} onChange={(event) => set("storage_min", toNumber(event.target.value))} />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <Label htmlFor="screen_min">Screen min (").</Label>
              <Input id="screen_min" type="number" step={0.1} value={form.screen_min ?? ""} onChange={(event) => set("screen_min", toNumber(event.target.value))} />
            </div>
            <div>
              <Label htmlFor="screen_max">Screen max (")</Label>
              <Input id="screen_max" type="number" step={0.1} value={form.screen_max ?? ""} onChange={(event) => set("screen_max", toNumber(event.target.value))} />
            </div>
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader title="Price & market" />
        <div className="grid gap-4 p-4 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <Label htmlFor="price_min">Price min (€)</Label>
            <Input id="price_min" type="number" min={0} value={form.price_min ?? ""} onChange={(event) => set("price_min", toNumber(event.target.value))} />
          </div>
          <div>
            <Label htmlFor="price_max">Price max (€)</Label>
            <Input id="price_max" type="number" min={0} value={form.price_max ?? ""} onChange={(event) => set("price_max", toNumber(event.target.value))} />
          </div>
          <div>
            <Label htmlFor="brand">Brand</Label>
            <Input id="brand" value={form.brand} onChange={(event) => set("brand", event.target.value)} placeholder="Lenovo" />
          </div>
          <div>
            <Label htmlFor="condition">Condition</Label>
            <Select id="condition" value={form.condition} onChange={(event) => set("condition", event.target.value)}>
              <option value="">Any</option>
              <option value="new">New</option>
              <option value="like_new">Like new</option>
              <option value="very_good">Very good</option>
              <option value="good">Good</option>
              <option value="fair">Fair</option>
              <option value="parts">For parts</option>
            </Select>
          </div>
          <div>
            <Label htmlFor="owner_type">Seller type (Leboncoin filter)</Label>
            <Select
              id="owner_type"
              value={form.owner_type}
              onChange={(event) => set("owner_type", event.target.value as "" | "private" | "pro")}
            >
              <option value="">Any seller</option>
              <option value="private">Private sellers only</option>
              <option value="pro">Pro sellers only</option>
            </Select>
          </div>
          <div className="sm:col-span-2 lg:col-span-4 flex flex-wrap gap-6 pt-1">
            <Switch checked={form.shipping_available} onChange={(value) => set("shipping_available", value)} label="Seller ships" />
            <Switch checked={form.include_missing_specs} onChange={(value) => set("include_missing_specs", value)} label="Include listings with missing specs" />
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader
          title="My good price"
          subtitle="Ads whose price after negotiation lands in this range (or near it) are sent to Telegram as a special alert and shown first"
        />
        <div className="grid gap-4 p-4 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <Label htmlFor="target_min_eur">From (€)</Label>
            <Input id="target_min_eur" type="number" min={0} placeholder="200" value={form.target_min_eur ?? ""} onChange={(event) => set("target_min_eur", toNumber(event.target.value))} />
          </div>
          <div>
            <Label htmlFor="target_max_eur">Up to (€)</Label>
            <Input id="target_max_eur" type="number" min={0} placeholder="250" value={form.target_max_eur ?? ""} onChange={(event) => set("target_max_eur", toNumber(event.target.value))} />
          </div>
          <div>
            <Label htmlFor="nego_discount_pct">Negotiation discount (%)</Label>
            <Input id="nego_discount_pct" type="number" min={0} max={60} value={form.nego_discount_pct ?? ""} onChange={(event) => set("nego_discount_pct", toNumber(event.target.value))} />
          </div>
          <div>
            <Label htmlFor="near_margin_pct">"Near" margin (%)</Label>
            <Input id="near_margin_pct" type="number" min={0} max={60} value={form.near_margin_pct ?? ""} onChange={(event) => set("near_margin_pct", toNumber(event.target.value))} />
          </div>
          {form.target_max_eur ? (
            <p className="text-xs text-ink-muted sm:col-span-2 lg:col-span-4">
              Example: an ad at {Math.round(form.target_max_eur / (1 - (form.nego_discount_pct ?? 15) / 100))} € is expected to end near{" "}
              {form.target_max_eur} € after a {form.nego_discount_pct ?? 15}% negotiation. Ads up to{" "}
              {Math.round((form.target_max_eur * (1 + (form.near_margin_pct ?? 15) / 100)) / (1 - (form.nego_discount_pct ?? 15) / 100))} € asking count as "near".
              Leave "Up to" empty to switch this off.
            </p>
          ) : null}
        </div>
      </Card>

      <Card>
        <CardHeader title="Automation &amp; Speed Tier" subtitle="Sniper mode uses 1 lean broad query, structured Leboncoin filters, timestamp stop, and instant Telegram push" />
        <div className="space-y-4 p-4">
          <div className="flex flex-wrap items-center gap-2">
            {(
              [
                { id: "standard", label: "Standard (Archive)", desc: "Multi-query sweeps, hourly/daily cycle digest" },
                { id: "sniper", label: "⚡ Sniper (Fast Alerts)", desc: "1 lean query, page 1–2 watermark stop, instant push" },
              ] as const
            ).map((option) => (
              <button
                key={option.id}
                type="button"
                onClick={() => {
                  setForm((cur) => ({
                    ...cur,
                    tier: option.id,
                    ...(option.id === "sniper" && !editing
                      ? { interval: "10m", shipping_available: true, owner_type: cur.owner_type || "private" }
                      : {}),
                  }));
                }}
                className={`rounded-lg border px-3 py-2 text-left transition-colors ${
                  form.tier === option.id
                    ? "border-primary bg-primary/12 text-ink"
                    : "border-border-control bg-surface-muted/60 text-ink-muted hover:text-ink"
                }`}
              >
                <p className="text-xs font-semibold">{option.label}</p>
                <p className="text-[11px] text-ink-muted">{option.desc}</p>
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-6">
            <div className="w-56">
              <Label htmlFor="interval">Auto re-search</Label>
              <Select
                id="interval"
                value={form.auto_check_enabled ? form.interval : "off"}
                onChange={(event) => {
                  const value = event.target.value;
                  set("auto_check_enabled", value !== "off");
                  if (value !== "off") set("interval", value);
                }}
              >
                <option value="off">Off (manual only)</option>
                <option value="5m">Every 5 min (Sniper)</option>
                <option value="10m">Every 10 min (Sniper)</option>
                <option value="15m">Every 15 min (Sniper)</option>
                <option value="30m">Every 30 min (Sniper)</option>
                <option value="1h">Every 1 hour</option>
                <option value="2h">Every 2 hours</option>
                <option value="4h">Every 4 hours</option>
                <option value="6h">Every 6 hours</option>
                <option value="12h">Every 12 hours</option>
                <option value="daily">Every 1 day</option>
              </Select>
            </div>
            <Switch checked={form.notify_telegram} onChange={(value) => set("notify_telegram", value)} label="Send best new deals to Telegram" />
          </div>
        </div>
      </Card>

      <div className="flex justify-end gap-2">
        <Link to="/searches">
          <Button type="button" variant="secondary">Cancel</Button>
        </Link>
        <Button type="submit" variant="primary" disabled={saveMutation.isPending}>
          <Save className="h-4 w-4" /> {editing ? "Save changes" : "Create search"}
        </Button>
      </div>
    </form>
  );
}
