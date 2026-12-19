"""System health: is the scanner working, is the OpenRouter key valid? Alerts when it is not."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import progress
from ..models import DzPrice, Listing, Run, Search, Settings
from . import telegram

BLOCKED_STREAK = 3
MIN_STALE_MINUTES = 120
STARTUP_GRACE_SECONDS = 20 * 60  # after a restart, give the first scan round time to finish
REMIND_AFTER = timedelta(hours=24)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _interval_minutes(interval: str) -> int:
    from ..scheduler import INTERVAL_MINUTES

    return INTERVAL_MINUTES.get(interval, 24 * 60)


def _key_state(db: Session, settings: Settings) -> str:
    """'missing' | 'rejected' | 'ok' | 'unknown'."""
    from ..intelligence import dz_market

    if not dz_market.api_key(settings):
        return "missing"
    rows = db.execute(
        select(DzPrice).where(DzPrice.manual.is_(False)).order_by(DzPrice.fetched_at.desc()).limit(5)
    ).scalars().all()
    if not rows:
        return "unknown"
    if any(r.ok for r in rows):
        return "ok"
    if any(("401" in (r.note or "") or "User not found" in (r.note or "") or "No auth" in (r.note or "")) for r in rows):
        return "rejected"
    return "unknown"


def _percentile(values: list[float], pct: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(float(ordered[idx]), 1)


def _latency_stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"samples": 0, "p50_sec": None, "p90_sec": None, "min_sec": None, "max_sec": None}
    return {
        "samples": len(values),
        "p50_sec": _percentile(values, 50),
        "p90_sec": _percentile(values, 90),
        "min_sec": round(float(min(values)), 1),
        "max_sec": round(float(max(values)), 1),
    }


def compute_metrics(db: Session, hours: int = 24) -> dict[str, Any]:
    """Fetch success rate and end-to-end alert latency metrics."""
    now = _now()
    cutoff = now - timedelta(hours=hours)

    runs = db.execute(select(Run).where(Run.started_at >= cutoff)).scalars().all()
    pages_attempted = 0
    pages_ok = 0
    pages_blocked = 0
    pages_failed = 0
    alerts_sent = 0
    by_strategy: dict[str, dict[str, int]] = {}
    stop_reasons: dict[str, int] = {}

    for run in runs:
        att = int(getattr(run, "pages_attempted", 0) or 0)
        ok = int(getattr(run, "pages_ok", 0) or 0)
        blk = int(getattr(run, "pages_blocked", 0) or 0)
        fld = int(getattr(run, "pages_failed", 0) or 0)
        pages_attempted += att
        pages_ok += ok
        pages_blocked += blk
        pages_failed += fld
        alerts_sent += int(getattr(run, "alerts_sent", 0) or 0)
        strat = getattr(run, "fetch_strategy", "") or "unknown"
        if att > 0:
            bucket = by_strategy.setdefault(strat, {"attempted": 0, "ok": 0, "blocked": 0, "failed": 0})
            bucket["attempted"] += att
            bucket["ok"] += ok
            bucket["blocked"] += blk
            bucket["failed"] += fld
        reason = getattr(run, "stop_reason", "") or ""
        if reason:
            stop_reasons[reason] = stop_reasons.get(reason, 0) + 1

    success_rate = round(pages_ok / pages_attempted * 100.0, 1) if pages_attempted > 0 else None
    block_rate = round(pages_blocked / pages_attempted * 100.0, 1) if pages_attempted > 0 else None

    alert_rows = db.execute(
        select(Listing).where(
            Listing.alert_latency_sec.is_not(None),
            (Listing.notified_at >= cutoff) | (Listing.target_alerted_at >= cutoff),
        )
    ).scalars().all()
    latency_window = hours
    if not alert_rows:
        week_cutoff = now - timedelta(days=7)
        alert_rows = db.execute(
            select(Listing).where(
                Listing.alert_latency_sec.is_not(None),
                (Listing.notified_at >= week_cutoff) | (Listing.target_alerted_at >= week_cutoff),
            )
        ).scalars().all()
        if alert_rows:
            latency_window = 24 * 7

    alert_latencies = [float(r.alert_latency_sec) for r in alert_rows if r.alert_latency_sec is not None]
    overheads = [
        max(0.0, float(r.alert_latency_sec) - float(r.first_seen_latency_sec))
        for r in alert_rows
        if r.alert_latency_sec is not None and r.first_seen_latency_sec is not None
    ]

    disc_rows = db.execute(
        select(Listing.first_seen_latency_sec).where(
            Listing.first_seen_latency_sec.is_not(None),
            Listing.first_seen_at >= cutoff,
        )
    ).scalars().all()
    disc_latencies = [float(v) for v in disc_rows if v is not None]

    return {
        "window_hours": hours,
        "fetch": {
            "runs_total": len(runs),
            "pages_attempted": pages_attempted,
            "pages_ok": pages_ok,
            "pages_blocked": pages_blocked,
            "pages_failed": pages_failed,
            "success_rate_pct": success_rate,
            "block_rate_pct": block_rate,
            "alerts_sent": alerts_sent,
            "by_strategy": by_strategy,
            "stop_reasons": stop_reasons,
        },
        "latency": {
            "window_hours": latency_window,
            "alert": _latency_stats(alert_latencies),
            "discovery": _latency_stats(disc_latencies),
            "alert_overhead_p50_sec": _percentile(overheads, 50),
        },
    }


def compute_health(db: Session, settings: Settings) -> dict[str, Any]:
    now = _now()
    runs = db.execute(select(Run).order_by(Run.id.desc()).limit(30)).scalars().all()
    streak = 0
    for run in runs:
        if run.status in ("blocked", "failed"):
            streak += 1
        elif run.status == "success":
            break
    last_success = next((r.finished_at for r in runs if r.status == "success" and r.finished_at), None)

    auto = db.execute(select(Search).where(Search.auto_check_enabled.is_(True))).scalars().all()
    expected = min((_interval_minutes(s.interval) for s in auto), default=None)
    age_min = (now - last_success).total_seconds() / 60 if last_success else None

    lookups = db.execute(
        select(DzPrice).where(DzPrice.manual.is_(False), DzPrice.fetched_at >= now - timedelta(hours=24))
    ).scalars().all()
    key = _key_state(db, settings)

    problems: list[dict[str, str]] = []
    if key in ("missing", "rejected"):
        problems.append({
            "kind": f"key_{key}", "severity": "error",
            "message": "No OpenRouter key saved." if key == "missing" else "OpenRouter rejected the API key (HTTP 401): no Algerian prices or verdicts until it is fixed. Often this means a management key was pasted: create a normal key at openrouter.ai/keys.",
        })
    from ..intelligence import dz_market

    if dz_market.out_of_credit():
        problems.append({
            "kind": "openrouter_no_credit", "severity": "error",
            "message": "OpenRouter is out of credit: new products cannot be priced, so no new deal alerts. Raise the key limit at openrouter.ai/keys.",
        })
    if streak >= BLOCKED_STREAK:
        problems.append({"kind": "scanner_blocked", "severity": "error", "message": f"The last {streak} scans were blocked or failed. Leboncoin may be blocking this IP."})
    if auto and settings.auto_check_enabled and progress.uptime_seconds() >= STARTUP_GRACE_SECONDS:
        stale_limit = max(MIN_STALE_MINUTES, 3 * (expected or 60))
        if age_min is None or age_min > stale_limit:
            problems.append({"kind": "scan_stale", "severity": "error", "message": "No successful scan for " + (f"{age_min / 60:.1f} h." if age_min is not None else "a long time.")})
    if settings.telegram_enabled and not (settings.telegram_chat_id or "").strip():
        problems.append({"kind": "telegram_no_chat", "severity": "warning", "message": "Telegram is enabled but no chat is linked yet."})

    return {
        "ok": not any(p["severity"] == "error" for p in problems),
        "problems": problems,
        "openrouter_key": key,
        "scan": {
            "last_success_at": last_success.isoformat() if last_success else None,
            "minutes_since_success": round(age_min) if age_min is not None else None,
            "blocked_streak": streak,
            "auto_searches": len(auto),
            "expected_interval_minutes": expected,
        },
        "dz_lookups_24h": {"ok": sum(1 for r in lookups if r.ok), "total": len(lookups)},
        "metrics": compute_metrics(db, 24),
    }


def check_and_alert(db: Session, settings: Settings) -> list[str]:
    """Send one Telegram alert per new problem (reminder after 24 h); clear state when it resolves."""
    health = compute_health(db, settings)
    state = dict(settings.system_alert_state or {})
    now = _now()
    sent: list[str] = []
    active = {p["kind"] for p in health["problems"] if p["severity"] == "error"}

    for problem in health["problems"]:
        if problem["severity"] != "error":
            continue
        last = state.get(problem["kind"])
        if last and now - datetime.fromisoformat(last) < REMIND_AFTER:
            continue
        if settings.telegram_enabled and (settings.telegram_chat_id or "").strip():
            result = telegram.send_message(settings, f"🚨 <b>Deal Finder problem</b>\n{problem['message']}")
            if not result["ok"]:
                continue
        state[problem["kind"]] = now.isoformat()
        sent.append(problem["kind"])

    resolved = [k for k in state if k not in active]
    for kind in resolved:
        state.pop(kind)
        if settings.telegram_enabled and (settings.telegram_chat_id or "").strip():
            telegram.send_message(settings, f"✅ Resolved: {kind.replace('_', ' ')}")
    if sent or resolved:
        settings.system_alert_state = state
        db.commit()
    return sent
