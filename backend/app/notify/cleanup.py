"""Keep the database and the Telegram chat clean.

- Ads older than 15 days, and ads deleted or sold on Leboncoin, are removed from the database, and their Telegram
  messages are deleted (or, when Telegram no longer allows it after 48 hours, replaced by a short note).
- Ads you marked contacted, bought, shipped or sold are kept.
- Every fresh ad is re-checked on Leboncoin every 12 hours; an ad that vanished from its search's results for
  two scans in a row is checked first.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..intelligence import freshness
from ..models import Listing, SearchListing, Settings, TgMessage
from . import telegram

EXPIRE_DAYS = 15
KEEP = ("contacted", "bought", "shipped", "sold")
RECHECK_EVERY = timedelta(hours=4)
MISSING_RECHECK_AFTER = timedelta(hours=1)  # an ad missing from two scans is re-checked at once (at most hourly)
MISSING_SCANS = 2
RECHECK_PER_TICK = 2  # keep gentle so background rechecks never starve scheduled scans
RECHECK_SCAN_COOLDOWN = timedelta(minutes=2)
CLEAN_EVERY_S = 15 * 60
EXPIRED_NOTE = "⌛ <i>Expired: this ad is more than {days} days old.</i>"
GONE_NOTE = "❌ <i>No longer on Leboncoin (deleted or sold).</i>"

_last_clean = 0.0


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def too_old(listing: Listing, now: Optional[datetime] = None) -> bool:
    age = freshness.age_hours(listing, now)
    return age is not None and age > EXPIRE_DAYS * 24


def retire_messages(db: Session, settings: Settings, listing: Listing, note: str, now: Optional[datetime] = None) -> dict[str, int]:
    """Delete (under 48 h) or overwrite every Telegram message about the ad, then forget them."""
    now = now or _now()
    done = {"deleted": 0, "edited": 0, "failed": 0}
    rows = db.execute(select(TgMessage).where(TgMessage.listing_id == listing.id)).scalars().all()
    ready = bool((settings.telegram_bot_token or "").strip() and (settings.telegram_chat_id or "").strip())
    for row in rows:
        if ready:
            age = (now - (row.sent_at or now)).total_seconds() / 3600
            done[telegram.retire_message(settings, row.message_id, bool(row.is_photo), age, note)] += 1
        db.delete(row)
    return done


def clean(db: Session, settings: Settings, now: Optional[datetime] = None, force: bool = False) -> dict[str, int]:
    """Remove expired and gone ads (every 15 minutes at most). Returns counts."""
    global _last_clean
    stats = {"expired": 0, "gone": 0, "kept": 0, "messages": 0}
    if not force and time.monotonic() - _last_clean < CLEAN_EVERY_S:
        return stats
    _last_clean = time.monotonic()
    now = now or _now()
    for listing in db.execute(select(Listing)).scalars().all():
        gone = listing.gone_at is not None or listing.is_active is False
        expired = too_old(listing, now)
        if not (gone or expired):
            continue
        note = GONE_NOTE if gone else EXPIRED_NOTE.format(days=EXPIRE_DAYS)
        result = retire_messages(db, settings, listing, note, now)
        stats["messages"] += result["deleted"] + result["edited"]
        if (listing.pipeline_status or "") in KEEP:
            stats["kept"] += 1  # your deals stay, without their old messages
            continue
        db.delete(listing)  # its search links, price history and negotiation drafts go with it
        stats["gone" if gone else "expired"] += 1
    db.commit()
    if any(stats.values()):
        print(f"[cleanup] {stats}")
    return stats


def _candidates(db: Session, now: datetime, limit: int) -> list[Listing]:
    rows = db.execute(
        select(Listing).join(SearchListing, SearchListing.listing_id == Listing.id)
        .where(Listing.gone_at.is_(None), Listing.is_active.is_not(False))
    ).scalars().unique().all()
    due = []
    for listing in rows:
        if not listing.url or too_old(listing, now) or (listing.pipeline_status or "") in ("bought", "shipped", "sold", "skipped"):
            continue
        checked = listing.last_checked_at
        missing = int(listing.missing_scans or 0) >= MISSING_SCANS
        if missing and (checked is None or now - checked >= MISSING_RECHECK_AFTER):
            due.append((0, checked or datetime.min, listing))
        elif checked is None or now - checked >= RECHECK_EVERY:
            due.append((1 if listing.notified_at or listing.target_alerted_at else 2, checked or datetime.min, listing))
    due.sort(key=lambda item: (item[0], item[1]))
    return [listing for _, _, listing in due[:limit]]


def recheck(db: Session, settings: Settings, now: Optional[datetime] = None, limit: int = RECHECK_PER_TICK) -> dict[str, Any]:
    """Look at a few ads' pages on Leboncoin. Gone ones are marked (and removed by ``clean``)."""
    from .. import progress
    from ..models import Run
    from ..scraping import leboncoin

    stats: dict[str, Any] = {"checked": 0, "gone": 0}
    if progress.running():  # never compete with a scan for the reader
        return stats
    now = now or _now()
    last_run_end = db.execute(select(Run.finished_at).where(Run.finished_at.is_not(None)).order_by(Run.finished_at.desc()).limit(1)).scalar_one_or_none()
    if last_run_end is not None and now - last_run_end < RECHECK_SCAN_COOLDOWN:
        return stats
    due = _candidates(db, now, limit)
    if not due:
        return stats
    session = leboncoin.make_session()
    for listing in due:
        state = leboncoin.check_ad_status(session, listing.url or "")
        listing.last_checked_at = now
        stats["checked"] += 1
        if state == "active":
            listing.missing_scans = 0
        elif state == "gone":
            listing.is_active, listing.gone_at, listing.freshness_score = False, now, 0.0
            stats["gone"] += 1
    db.commit()
    if stats["gone"]:
        clean(db, settings, now, force=True)
    return stats


def telegram_escape(text: Optional[str]) -> str:
    import html

    return html.escape(text or "", quote=False)
