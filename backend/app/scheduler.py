from __future__ import annotations

import random
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from . import progress
from .db import SessionLocal
from .models import Listing, Search
from .notify import cleanup, poller, system
from .search.runner import run_search

scheduler = None  # created in start_scheduler (apscheduler is not installed on serverless)
_lock = threading.Lock()

INTERVAL_HOURS = {"1h": 1, "2h": 2, "4h": 4, "6h": 6, "12h": 12, "daily": 24}
INTERVAL_MINUTES = {
    "5m": 5,
    "10m": 10,
    "15m": 15,
    "30m": 30,
    **{k: v * 60 for k, v in INTERVAL_HOURS.items()},
}
DAILY_HOUR_UTC = 7  # 08:00 Algeria time (UTC+1)
RETRY_INTERVAL = timedelta(hours=1)
SNIPER_RETRY_INTERVAL = timedelta(minutes=15)
TICK_MINUTES = 1  # check every minute so 5m/10m sniper slots fire promptly

SEARCH_GAP_SECONDS = (25, 45)  # polite pause between standard searches
SNIPER_GAP_SECONDS = (8, 15)  # shorter gap between sniper searches
MAX_CONSECUTIVE_RATE_LIMITS = 2


def _is_sniper(search: Search) -> bool:
    return getattr(search, "tier", "standard") == "sniper"


def _retry_interval_for(search: Search) -> timedelta:
    return SNIPER_RETRY_INTERVAL if _is_sniper(search) else RETRY_INTERVAL


def current_slot(now: datetime, interval: str) -> datetime:
    """Latest clock-aligned UTC cycle boundary at or before ``now``."""
    mins = INTERVAL_MINUTES.get(interval, 1440)
    if mins < 60:
        return now.replace(minute=(now.minute // mins) * mins, second=0, microsecond=0)
    base = now.replace(minute=0, second=0, microsecond=0)
    if interval == "daily":
        slot = base.replace(hour=DAILY_HOUR_UTC)
        return slot if now >= slot else slot - timedelta(days=1)
    hours = INTERVAL_HOURS.get(interval, 24)
    return base.replace(hour=(base.hour // hours) * hours)


def next_slot(now: datetime, interval: str) -> datetime:
    """Upcoming clock-aligned UTC cycle boundary strictly after ``now``."""
    mins = INTERVAL_MINUTES.get(interval, 1440)
    return current_slot(now, interval) + timedelta(minutes=mins)


def _has_succeeded(db, search_id: int) -> bool:
    from .models import Run

    return (
        db.execute(
            select(Run.id).where(Run.search_id == search_id, Run.status == "success").limit(1)
        ).scalar_one_or_none()
        is not None
    )


def is_retry_due(db, search: Search, now: datetime) -> bool:
    """True when a failed/blocked search is ready for its automatic retry (15m sniper / 1h standard)."""
    if search.last_run_status not in ("failed", "blocked") or search.last_run_at is None:
        return False
    interval = _retry_interval_for(search)
    if now - search.last_run_at < interval - timedelta(minutes=TICK_MINUTES):
        return False
    if search.auto_check_enabled:
        return True
    # Even a manual-only new search retries until its first scan succeeds.
    return not _has_succeeded(db, search.id)


def is_due(db, search: Search, now: datetime) -> bool:
    """True when the search should run in this tick (aligned cycle slot OR 1h failure retry)."""
    if is_retry_due(db, search, now):
        return True
    if not search.auto_check_enabled:
        return False
    slot = current_slot(now, search.interval)
    anchor = search.last_cycle_slot or search.last_run_at
    return anchor is None or anchor < slot


def next_due(search: Search, now: datetime) -> tuple[datetime, bool]:
    """Return ``(due_at_utc, is_retry)`` for UI countdowns."""
    slot_due = None
    if search.auto_check_enabled:
        slot = current_slot(now, search.interval)
        anchor = search.last_cycle_slot or search.last_run_at
        slot_due = now if (anchor is None or anchor < slot) else next_slot(now, search.interval)
    if search.last_run_status in ("failed", "blocked") and search.last_run_at is not None:
        retry_at = search.last_run_at + _retry_interval_for(search)
        if slot_due is None or retry_at < slot_due:
            return retry_at, True
    return (slot_due or now), False
def housekeeping(db, settings, now: datetime) -> None:
    """Cheap upkeep done on every tick; never raises."""
    for name, func in (
        ("system alerts", lambda: system.check_and_alert(db, settings)),
        ("availability re-check", lambda: cleanup.recheck(db, settings, now)),  # deleted / sold ads on Leboncoin
        ("expired and gone ads", lambda: cleanup.clean(db, settings, now)),  # older than 15 days, or gone
        # the long-polling thread reads Telegram when it runs; two readers at once would make Telegram refuse both
        ("telegram updates", lambda: None if polling() else poller.process_updates(db, settings)),
    ):
        try:
            func()
        except Exception as exc:
            db.rollback()
            print(f"[scheduler] {name} failed: {type(exc).__name__}: {exc}")


LONG_POLL_SECONDS = 25
_poll_thread: threading.Thread | None = None
_stop_polling = threading.Event()


def polling() -> bool:
    return _poll_thread is not None and _poll_thread.is_alive()


def poll_telegram(wait: int = 0) -> int:
    """Button presses and commands. With ``wait``, Telegram holds the request until something arrives."""
    progress.tick("telegram_poll")
    try:
        with SessionLocal() as db:
            from .api.helpers import get_settings

            return poller.process_updates(db, get_settings(db), wait)
    except Exception as exc:
        print(f"[telegram] poll failed: {type(exc).__name__}: {exc}")
        return -1


def _poll_forever() -> None:
    """Long polling: a tap is handled as soon as Telegram receives it, and a slow reply never skips a poll."""
    from .api.helpers import get_settings
    from .notify import telegram

    menu_set_for = ""
    while not _stop_polling.is_set():
        try:
            with SessionLocal() as db:
                settings = get_settings(db)
                ready = poller.ready(settings)
                token = settings.telegram_bot_token or ""
            if not ready:
                _stop_polling.wait(10)
                continue
            if menu_set_for != token and telegram.set_commands(token)["ok"]:
                menu_set_for = token  # commands appear in Telegram's / menu
            started = time.monotonic()
            if poll_telegram(LONG_POLL_SECONDS) <= 0 and time.monotonic() - started < 2:
                _stop_polling.wait(3)  # Telegram refused or the network is down: do not spin
        except Exception as exc:  # the thread must never die
            print(f"[telegram] poll loop: {type(exc).__name__}: {exc}")
            _stop_polling.wait(5)


def check_due_searches(budget_seconds: float | None = None) -> dict:
    """Run every search that is due. With a budget, stop starting new ones once it is spent
    (the rest stay due and are picked up by the next tick)."""
    result = {"ran": [], "skipped_for_budget": 0, "busy": False}
    if not _lock.acquire(blocking=False):
        result["busy"] = True
        return result
    started = time.monotonic()
    progress.tick("scan_tick")
    try:
        with SessionLocal() as db:
            from .api.helpers import get_settings

            settings = get_settings(db)
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            housekeeping(db, settings, now)
            if not settings.auto_check_enabled:
                return result
            searches = db.execute(
                select(Search)
                .where(
                    Search.auto_check_enabled.is_(True)
                    | Search.last_run_status.in_(("failed", "blocked"))
                )
                .order_by(Search.id)
            ).scalars().all()
            # Sniper tier always runs first
            searches.sort(key=lambda s: (0 if _is_sniper(s) else 1, s.id or 0))
            busy = {run["search_id"] for run in progress.running()}
            standard_runs = []
            rate_limit_streak = 0
            for search in searches:
                if search.id in busy:  # a manual/initial scan of it is already running
                    continue
                if not is_due(db, search, now):
                    continue
                if budget_seconds is not None and time.monotonic() - started > budget_seconds:
                    result["skipped_for_budget"] += 1
                    continue
                if rate_limit_streak >= MAX_CONSECUTIVE_RATE_LIMITS:
                    result["rate_limited"] = True
                    break
                if result["ran"] and budget_seconds is None:
                    gap = SNIPER_GAP_SECONDS if _is_sniper(search) else SEARCH_GAP_SECONDS
                    time.sleep(random.uniform(*gap))
                result["ran"].append(search.id)
                sniper = _is_sniper(search)
                # Claim the aligned slot first so a crash/timeout never retries every minute.
                if search.auto_check_enabled:
                    search.last_cycle_slot = current_slot(now, search.interval)
                search.last_run_at = now
                db.commit()
                try:
                    run = run_search(db, search.id, trigger="auto", pages=None)
                    if not sniper:
                        standard_runs.append(run)
                    if getattr(run, "status", "") == "blocked" and "429" in str(getattr(run, "error", "") or ""):
                        rate_limit_streak += 1
                    else:
                        rate_limit_streak = 0
                except Exception as exc:  # keep the scheduler alive
                    search.last_run_status = "failed"
                    search.last_run_at = now
                    db.commit()
                    print(f"[scheduler] search {search.id} failed: {exc}")
            # Standard searches keep a single cycle digest; sniper ticks stay silent unless an alert fires.
            if standard_runs:
                try:
                    from .notify import deals

                    deals.send_round_digest(db, settings, len(standard_runs), standard_runs)
                except Exception as exc:  # a digest must never stop the scheduler
                    print(f"[scheduler] digest failed: {type(exc).__name__}: {exc}")
    finally:
        _lock.release()
    return result


def start_scheduler() -> None:
    global scheduler
    if scheduler is not None and scheduler.running:
        return
    from apscheduler.schedulers.background import BackgroundScheduler

    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(
        check_due_searches,
        "interval",
        minutes=TICK_MINUTES,
        id="auto_check",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    global _poll_thread
    if not polling():
        _stop_polling.clear()
        _poll_thread = threading.Thread(target=_poll_forever, daemon=True, name="telegram-poll")
        _poll_thread.start()


def stop_scheduler() -> None:
    if scheduler is not None and scheduler.running:
        scheduler.shutdown(wait=False)
    _stop_polling.set()
