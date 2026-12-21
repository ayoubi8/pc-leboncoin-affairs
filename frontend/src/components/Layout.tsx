import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, NavLink, Outlet } from "react-router-dom";
import {
  Activity,
  BookOpen,
  Crosshair,
  FlaskConical,
  Kanban,
  Monitor,
  Moon,
  Plus,
  Search,
  Settings as SettingsIcon,
  Sun,
  Trophy,
} from "lucide-react";
import { api } from "../lib/api";
import { cn } from "../lib/utils";
import { applyTheme, getThemePreference, watchSystemTheme, type ThemePreference } from "../lib/theme";
import { useLive, useLiveWatcher } from "../lib/useLive";
import LivePanel, { Dot, LivePill, RadarPill } from "./LivePanel";
import { Button, Toaster } from "./ui";

const DESKTOP_NAV = [
  { to: "/", label: "Sniper Feed", icon: Crosshair, end: true, badgeKey: null as null | "deals" | "pipeline" },
  { to: "/deals", label: "Best Deals", icon: Trophy, end: true, badgeKey: "deals" as const },
  { to: "/pipeline", label: "Pipeline", icon: Kanban, end: true, badgeKey: "pipeline" as const },
  { to: "/price-book", label: "Price Book", icon: BookOpen, end: true, badgeKey: null },
  { to: "/experiment", label: "Experiment", icon: FlaskConical, end: true, badgeKey: null },
  { to: "/searches", label: "Searches", icon: Search, end: false, badgeKey: null },
  { to: "/live", label: "Live Activity", icon: Activity, end: true, badgeKey: null },
  { to: "/settings", label: "Settings", icon: SettingsIcon, end: true, badgeKey: null },
];

const MOBILE_NAV = [
  { to: "/", label: "Feed", icon: Crosshair, end: true },
  { to: "/deals", label: "Deals", icon: Trophy, end: true },
  { to: "/pipeline", label: "Pipeline", icon: Kanban, end: true },
  { to: "/price-book", label: "Prices", icon: BookOpen, end: true },
  { to: "/searches", label: "Searches", icon: Search, end: false },
  { to: "/settings", label: "Settings", icon: SettingsIcon, end: true },
];

const THEME_ORDER: ThemePreference[] = ["dark", "light", "system"];
const THEME_LABEL: Record<ThemePreference, string> = {
  light: "Light",
  dark: "Dark",
  system: "System",
};

function ThemeToggle() {
  const [preference, setPreference] = useState<ThemePreference>(getThemePreference());

  useEffect(() => watchSystemTheme(), []);

  function cycle() {
    const index = THEME_ORDER.indexOf(preference);
    const next = THEME_ORDER[(index + 1) % THEME_ORDER.length];
    setPreference(next);
    applyTheme(next);
  }

  const Icon = preference === "light" ? Sun : preference === "dark" ? Moon : Monitor;

  return (
    <button
      type="button"
      onClick={cycle}
      className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium text-ink-muted transition-colors hover:bg-surface-muted hover:text-ink"
      title={`Theme: ${THEME_LABEL[preference]}`}
    >
      <Icon className="h-3.5 w-3.5" />
      <span>Theme: {THEME_LABEL[preference]}</span>
    </button>
  );
}

function ThemeToggleInline() {
  const [preference, setPreference] = useState<ThemePreference>(getThemePreference());
  const Icon = preference === "light" ? Sun : preference === "dark" ? Moon : Monitor;
  return (
    <button
      type="button"
      onClick={() => {
        const index = THEME_ORDER.indexOf(preference);
        const next = THEME_ORDER[(index + 1) % THEME_ORDER.length];
        setPreference(next);
        applyTheme(next);
      }}
      className="rounded-lg p-2 text-ink-muted hover:bg-surface-muted hover:text-ink"
      aria-label="Toggle theme"
    >
      <Icon className="h-4 w-4" />
    </button>
  );
}

export default function Layout() {
  useLiveWatcher();
  const { live } = useLive();

  const { data: settings } = useQuery({
    queryKey: ["settings"],
    queryFn: api.settings.get,
    staleTime: 60_000,
  });
  const { data: deals } = useQuery({
    queryKey: ["best-deals"],
    queryFn: api.listings.bestDeals,
    staleTime: 60_000,
  });
  const { data: pipeline } = useQuery({
    queryKey: ["pipeline"],
    queryFn: api.ops.pipeline,
    staleTime: 60_000,
  });

  const dealsCount = deals?.length ?? 0;
  const activePipelineCount = pipeline
    ? pipeline.rows.filter((r) => ["contacted", "bought", "shipped"].includes(r.pipeline_status)).length
    : 0;
  const rate = settings?.eur_dzd_parallel ?? 280;
  const tgOnline =
    !!live?.telegram.enabled &&
    !!live?.telegram.linked &&
    live.telegram.last_poll_s_ago !== null &&
    live.telegram.last_poll_s_ago < 60;

  return (
    <div className="min-h-screen bg-page text-ink lg:flex">
      <aside className="hidden w-60 shrink-0 flex-col overflow-y-auto border-r border-border bg-surface px-3 py-4 lg:sticky lg:top-0 lg:flex lg:h-screen">
        <Link to="/" className="mb-6 flex items-center gap-2.5 px-2">
          <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-primary/30 bg-primary/15 text-primary glow-emerald">
            <Crosshair className="h-4 w-4" />
          </span>
          <div className="min-w-0">
            <p className="text-sm font-bold leading-tight tracking-tight text-ink">Deal Sniper</p>
            <p className="text-[11px] text-ink-muted">Leboncoin → Algeria</p>
          </div>
        </Link>

        <nav className="flex flex-1 flex-col gap-1">
          {DESKTOP_NAV.map((item) => {
            const badge =
              item.badgeKey === "deals"
                ? dealsCount
                : item.badgeKey === "pipeline"
                  ? activePipelineCount
                  : 0;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  cn(
                    "flex items-center gap-2.5 rounded-lg border px-3 py-2 text-sm transition-colors",
                    isActive
                      ? "border-primary/25 bg-primary/12 font-semibold text-primary"
                      : "border-transparent text-ink-muted hover:bg-surface-muted/80 hover:text-ink",
                  )
                }
              >
                <item.icon className="h-4 w-4 shrink-0" />
                <span className="flex-1 truncate">{item.label}</span>
                {badge > 0 ? (
                  <span
                    className={cn(
                      "font-mono-num rounded-full px-1.5 py-0.5 text-[10px] font-bold leading-none",
                      item.badgeKey === "deals"
                        ? "bg-success-bg text-success-ink"
                        : "bg-warning-bg text-warning-ink",
                    )}
                  >
                    {badge}
                  </span>
                ) : null}
              </NavLink>
            );
          })}
        </nav>

        <LivePanel />

        <div className="mt-3 border-t border-border pt-2">
          <ThemeToggle />
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Desktop sticky top radar strip */}
        <header className="sticky top-0 z-30 hidden items-center justify-between gap-3 border-b border-border bg-page/85 px-6 py-2.5 backdrop-blur-md lg:flex">
          <RadarPill />
          <div className="flex items-center gap-2.5">
            <Link
              to="/settings"
              className="font-mono-num rounded-full border border-success-border bg-success-bg px-3 py-1.5 text-[11px] font-semibold text-success-ink transition-opacity hover:opacity-85"
              title="Parallel EUR/DZD exchange rate (click to edit in Settings)"
            >
              1 € = {Math.round(rate)} DA
            </Link>
            <Link
              to="/live"
              className="flex items-center gap-1.5 rounded-full border border-border bg-surface px-3 py-1.5 text-[11px] font-medium text-ink-secondary transition-colors hover:border-border-strong"
            >
              <Dot tone={!live?.telegram.enabled ? "idle" : tgOnline ? "ok" : "warn"} />
              <span>
                Telegram · {!live?.telegram.enabled ? "Off" : tgOnline ? "Online" : "Pending"}
              </span>
            </Link>
            <Link to="/searches/new">
              <Button variant="primary" size="sm">
                <Plus className="h-3.5 w-3.5" /> New Search
              </Button>
            </Link>
          </div>
        </header>

        {/* Mobile header */}
        <header className="sticky top-0 z-30 flex items-center justify-between border-b border-border bg-surface/90 px-3 py-2.5 backdrop-blur-md lg:hidden">
          <Link to="/" className="flex items-center gap-2">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg border border-primary/30 bg-primary/15 text-primary">
              <Crosshair className="h-3.5 w-3.5" />
            </span>
            <span className="text-sm font-bold tracking-tight">Deal Sniper</span>
          </Link>
          <div className="flex items-center gap-1.5">
            <LivePill />
            <ThemeToggleInline />
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1440px] flex-1 px-3 py-4 pb-24 sm:px-5 lg:px-6 lg:py-5 lg:pb-8">
          <Outlet />
        </main>

        {/* Mobile bottom navigation */}
        <nav className="fixed bottom-0 left-0 right-0 z-30 grid grid-cols-6 border-t border-border bg-surface/95 backdrop-blur-md lg:hidden">
          {MOBILE_NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                cn(
                  "flex min-w-0 flex-col items-center gap-1 py-2 text-[10px]",
                  isActive ? "font-semibold text-primary" : "text-ink-muted",
                )
              }
            >
              <item.icon className="h-4 w-4" />
              <span className="max-w-full truncate">{item.label}</span>
            </NavLink>
          ))}
        </nav>
      </div>

      <Toaster />
    </div>
  );
}
