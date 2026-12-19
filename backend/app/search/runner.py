from __future__ import annotations

import random
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import progress
from ..intelligence import freshness
from ..intelligence.analyze import analyze_listing
from ..models import Listing, PriceSnapshot, Run, Search, SearchListing, Settings
from ..processing.dedup import dedupe_ads, listing_fingerprint, price_changed
from ..scraping import leboncoin
from .query_generator import GeneratedQuery, generate_queries


def get_settings(db: Session) -> Settings:
    settings = db.get(Settings, 1)
    if settings is None:
        settings = Settings(id=1)
        db.add(settings)
        db.commit()
        db.refresh(settings)
    return settings


def _find_listing(db: Session, ad: dict[str, Any]) -> Optional[Listing]:
    if ad.get("list_id"):
        found = db.execute(
            select(Listing).where(Listing.list_id == ad["list_id"])
        ).scalar_one_or_none()
        if found:
            return found
    url = (ad.get("url") or "").split("?")[0].rstrip("/")
    candidates = {value for value in (ad.get("url") or "", url) if value}
    if candidates:
        return db.execute(
            select(Listing).where(Listing.url.in_(candidates))
        ).scalars().first()
    return None


KNOWN_STOP_RATIO = 0.7  # fallback stop when no timestamp watermark exists yet
WATERMARK_SKEW_SECONDS = 60  # safety window for same-minute postings
WATERMARK_CONSECUTIVE = 3  # consecutive non-boosted ads <= cutoff to stop paging


def _ad_sort_ts(ad: dict[str, Any]) -> Optional[datetime]:
    return freshness.parse_paris(ad.get("index_date") or "") or freshness.parse_paris(
        ad.get("first_publication_date") or ""
    )


def _hit_watermark(page_ads: list[dict[str, Any]], watermark: Optional[datetime]) -> bool:
    """True when non-boosted ads on this page have reached the previous scan's watermark."""
    if watermark is None:
        return False
    cutoff = watermark - timedelta(seconds=WATERMARK_SKEW_SECONDS)
    consecutive = 0
    seen_ts = 0
    old_ts = 0
    for ad in page_ads:
        if ad.get("is_boosted"):
            continue  # boosted ads are pinned to the top with old timestamps
        ts = _ad_sort_ts(ad)
        if ts is None:
            continue
        seen_ts += 1
        if ts <= cutoff:
            old_ts += 1
            consecutive += 1
            if consecutive >= WATERMARK_CONSECUTIVE:
                return True
        else:
            consecutive = 0
    return seen_ts > 0 and old_ts == seen_ts


def _newest_non_boosted_ts(ads: list[dict[str, Any]]) -> Optional[datetime]:
    timestamps = [_ad_sort_ts(ad) for ad in ads if not ad.get("is_boosted")]
    valid = [t for t in timestamps if t is not None]
    return max(valid) if valid else None


def _known_ratio(db: Session, ads: list[dict[str, Any]]) -> float:
    ids = [ad["list_id"] for ad in ads if ad.get("list_id")]
    if not ids:
        return 0.0
    known = set(db.execute(select(Listing.list_id).where(Listing.list_id.in_(ids))).scalars())
    return len(known) / len(ids)


def _find_repost(db: Session, fingerprint: str) -> Optional[Listing]:
    if not fingerprint:
        return None
    return db.execute(
        select(Listing)
        .where(Listing.fingerprint == fingerprint, Listing.repost_of_id.is_(None))
        .order_by(Listing.id)
    ).scalars().first()


def upsert_ads(
    db: Session,
    settings: Settings,
    search: Search,
    run: Optional[Run],
    ads: list[dict[str, Any]],
) -> dict[str, Any]:
    new_listings: list[Listing] = []
    changed_listings: list[Listing] = []
    linked_listings: list[Listing] = []  # already stored (e.g. from a deleted search) but new to THIS search
    touched: list[Listing] = []

    for position, ad in enumerate(ads, start=1):
        if run is not None:
            progress.update_run(run.id, stage="pricing", detail=f"ad {position}/{len(ads)}", ads_done=position - 1, ads_total=len(ads))
        listing = _find_listing(db, ad)
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        if listing is None:
            listing = Listing(
                list_id=ad.get("list_id"),
                url=ad.get("url") or "",
                subject=ad.get("subject") or "",
                price_cents=ad.get("price_cents"),
                price_eur=ad.get("price_eur"),
                category_id=ad.get("category_id") or "",
                city=ad.get("city") or "",
                zipcode=ad.get("zipcode") or "",
                department=ad.get("department") or "",
                brand=ad.get("brand") or "",
                condition=ad.get("condition") or "",
                description=ad.get("description") or "",
                images=ad.get("images") or [],
                first_publication_date=ad.get("first_publication_date") or "",
                index_date=ad.get("index_date") or "",
                seller_id=ad.get("seller_id") or "",
                is_boosted=bool(ad.get("is_boosted")),
                is_pro=bool(ad.get("is_pro")),
                raw=ad.get("raw") or {},
                first_seen_at=now,
                last_seen_at=now,
            )
            listing.fingerprint = listing_fingerprint(ad)
            original = _find_repost(db, listing.fingerprint)
            if original is not None:
                # Same seller re-posted the same ad: link it and never alert twice for it.
                listing.repost_of_id = original.id
                listing.notified_at = original.notified_at
                listing.pipeline_status = original.pipeline_status or ""
                original.repost_count = (original.repost_count or 0) + 1
                listing.repost_count = original.repost_count
            db.add(listing)
            pub_utc = freshness.parse_paris(listing.first_publication_date or "")
            if pub_utc is not None:
                listing.first_seen_latency_sec = round(max(0.0, (now - pub_utc).total_seconds()), 1)
            db.flush()
            new_listings.append(listing)
            db.add(PriceSnapshot(listing_id=listing.id, price_eur=listing.price_eur, run_id=run.id if run else None))
        else:
            previous = listing.price_eur
            if ad.get("price_eur") is not None:
                listing.price_eur = ad.get("price_eur")
                listing.price_cents = ad.get("price_cents") or listing.price_cents
            listing.last_seen_at = now
            if ad.get("index_date"):
                listing.index_date = ad["index_date"]
            if not listing.fingerprint:
                listing.fingerprint = listing_fingerprint(ad)
            if not listing.subject:
                listing.subject = ad.get("subject") or ""
            if not listing.description:
                listing.description = ad.get("description") or ""
            images = ad.get("images") or []
            if images:
                listing.images = images
            if not listing.url:
                listing.url = ad.get("url") or ""
            if price_changed(previous, listing.price_eur):
                changed_listings.append(listing)
                if (listing.pipeline_status or "") in ("skipped", "losing"):
                    listing.pipeline_status = ""
                    listing.tg_seen_at = None
                db.add(PriceSnapshot(listing_id=listing.id, price_eur=listing.price_eur, run_id=run.id if run else None))

        link = db.execute(
            select(SearchListing).where(
                SearchListing.search_id == search.id,
                SearchListing.listing_id == listing.id,
            )
        ).scalar_one_or_none()
        if link is None:
            db.add(SearchListing(search_id=search.id, listing_id=listing.id, run_id=run.id if run else None))
            if listing not in new_listings:
                linked_listings.append(listing)
        elif run is not None:
            link.run_id = run.id

        touched.append(listing)

    db.flush()

    for listing in touched:
        is_new = listing in new_listings
        is_changed = listing in changed_listings
        if is_new or is_changed or listing.last_analyzed_at is None:
            analyze_listing(db, settings, listing, search, force=is_new)

    db.commit()

    return {
        "new": len(new_listings),
        "updated": len(changed_listings),
        "skipped": max(0, len(ads) - len(new_listings) - len(changed_listings)),
        "touched": len(touched),
        "new_listings": new_listings,
        "changed_listings": changed_listings,
        "linked_listings": linked_listings,
    }


def drop_expired(ads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from ..intelligence import freshness
    from ..notify.cleanup import EXPIRE_DAYS

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    kept = []
    for ad in ads:
        published = freshness.parse_paris(ad.get("first_publication_date") or "")
        if published is None or (now - published).total_seconds() <= EXPIRE_DAYS * 86400:
            kept.append(ad)
    return kept


def count_missing(db: Session, search: Search, unique: list[dict[str, Any]]) -> int:
    """Ads of this search published inside the time window this scan covered but absent from its results were
    probably deleted or sold: count the misses so the availability re-check looks at them first."""
    from ..intelligence import freshness

    found = {str(ad.get("list_id")) for ad in unique if ad.get("list_id")}
    dates = [freshness.parse_paris(ad.get("first_publication_date") or "") for ad in unique]
    dates = [d for d in dates if d is not None]
    if not found or not dates:
        return 0
    oldest = min(dates)
    rows = db.execute(
        select(Listing).join(SearchListing, SearchListing.listing_id == Listing.id).where(SearchListing.search_id == search.id)
    ).scalars().all()
    missed = 0
    for listing in rows:
        if not listing.list_id or listing.gone_at is not None or listing.is_active is False:
            continue
        if listing.list_id in found:
            listing.missing_scans = 0
            continue
        published = freshness.parse_paris(listing.first_publication_date or "")
        if published is not None and published >= oldest:
            listing.missing_scans = int(listing.missing_scans or 0) + 1
            missed += 1
    db.commit()
    return missed


def run_search(
    db: Session,
    search_id: int,
    trigger: str = "manual",
    pages: Optional[int] = None,
    delay: float = 3.5,
) -> Run:
    search = db.get(Search, search_id)
    if search is None:
        raise ValueError(f"search {search_id} not found")

    is_sniper = getattr(search, "tier", "standard") == "sniper"
    max_pages = max(1, int(pages)) if pages is not None else (2 if is_sniper else 3)

    settings = get_settings(db)
    run = Run(search_id=search.id, trigger=trigger, status="running", started_at=datetime.now(timezone.utc).replace(tzinfo=None))
    db.add(run)
    db.commit()
    db.refresh(run)
    run_id, search_name = run.id, search.name

    queries: list[GeneratedQuery] = generate_queries(search)
    run.queries_total = len(queries)
    db.commit()
    progress.start_run(run_id, search.id, search_name, len(queries), trigger)
    progress.update_run(run_id, stage="fetching")

    ads: list[dict[str, Any]] = []
    blocked = False
    error: Optional[str] = None
    pages_attempted = 0
    pages_ok = 0
    pages_blocked = 0
    pages_failed = 0
    strategies_seen: set[str] = set()
    stop_reason = ""
    session = leboncoin.make_session()
    watermark = search.last_seen_pub_at

    try:
        for index, query in enumerate(queries):
            query_stop = ""
            for page in range(1, max_pages + 1):
                progress.update_run(run_id, page=page, detail=f"query {index + 1}/{len(queries)}, page {page}")
                pages_attempted += 1
                result = leboncoin.fetch_page(
                    session,
                    query.text,
                    page=page,
                    category=query.params.get("category", ""),
                    price_min=query.params.get("price_min"),
                    price_max=query.params.get("price_max"),
                    shippable=bool(query.params.get("shippable")),
                    owner_type=query.params.get("owner_type", ""),
                )
                if getattr(result, "strategy", ""):
                    strategies_seen.add(result.strategy)
                if result.blocked:
                    blocked = True
                    pages_blocked += 1
                    error = result.error
                    query_stop = "blocked"
                    break
                if result.error:
                    pages_failed += 1
                    error = result.error
                    query_stop = "error"
                    break
                pages_ok += 1
                if not result.ads:
                    query_stop = "empty"
                    break
                page_ads = [leboncoin.normalize_ad(raw) for raw in result.ads]
                ads.extend(page_ads)
                progress.update_run(run_id, ads_found=len(ads))
                if watermark is not None and _hit_watermark(page_ads, watermark):
                    query_stop = "watermark"
                    break
                if page < max_pages:
                    if _known_ratio(db, page_ads) >= KNOWN_STOP_RATIO:
                        query_stop = "known_ratio"
                        break  # sorted newest-first: the remaining pages are already in DB
                    time.sleep(delay * random.uniform(0.7, 1.4))
                else:
                    query_stop = "page_limit"
            if query_stop:
                stop_reason = query_stop
            progress.update_run(run_id, queries_done=index + 1)
            if blocked:
                break
            if index < len(queries) - 1:
                time.sleep(delay * random.uniform(0.7, 1.4))

        run.pages_attempted = pages_attempted
        run.pages_ok = pages_ok
        run.pages_blocked = pages_blocked
        run.pages_failed = pages_failed
        run.fetch_strategy = (
            next(iter(strategies_seen))
            if len(strategies_seen) == 1
            else ("mixed" if strategies_seen else "")
        )
        run.stop_reason = stop_reason

        # local price filters
        if search.price_min is not None:
            ads = [ad for ad in ads if ad.get("price_eur") is None or ad["price_eur"] >= search.price_min]
        if search.price_max is not None:
            ads = [ad for ad in ads if ad.get("price_eur") is None or ad["price_eur"] <= search.price_max]

        unique = dedupe_ads(ads)
        run.results_total = len(unique)
        unique = drop_expired(unique)  # older than 15 days: the cleanup would only delete them again
        progress.update_run(run_id, stage="saving", detail=f"{len(unique)} ads", ads_found=len(unique))

        counts = upsert_ads(db, settings, search, run, unique)
        run.new_count = counts["new"]
        run.updated_count = counts["updated"]
        run.skipped_count = counts["skipped"]

        # Advance the high-water mark only on a clean fetch (never after a block/error).
        if not blocked and not error and pages_ok > 0:
            newest_ts = _newest_non_boosted_ts(unique)
            if newest_ts is not None:
                if search.last_seen_pub_at is None or newest_ts > search.last_seen_pub_at:
                    search.last_seen_pub_at = newest_ts

        # Ads new to this search count for alerts even if the database already knew them; the alert gate
        # still drops anything stale or already alerted.
        fresh_for_search = counts["new_listings"] + counts["linked_listings"]
        alerts_sent = 0
        if settings.telegram_enabled and search.notify_telegram:
            from ..notify import deals

            progress.update_run(run_id, stage="alerting", detail="")
            # Phase A — Instant 0ms pass before any LLM enrichment call
            try:
                t_stats = deals.notify_targets(db, settings, search)
                alerts_sent += int(t_stats.get("sent", 0))
            except Exception as exc:
                db.rollback()
                print(f"[notify] target alerts search {search.id}: {type(exc).__name__}: {exc}")

            if fresh_for_search or counts["changed_listings"]:
                try:
                    i_stats = deals.notify_run(
                        db,
                        settings,
                        search,
                        fresh_for_search,
                        counts["changed_listings"],
                        enrich_first=False,
                    )
                    alerts_sent += int(i_stats.get("sent", 0))
                except Exception as exc:
                    db.rollback()
                    print(f"[notify] instant alerts search {search.id}: {type(exc).__name__}: {exc}")

                # Phase B — Enrich unpriced ads, then alert newly priced winners
                try:
                    from ..intelligence import enrich

                    enrich.run_for(db, settings, search, fresh_for_search + counts["changed_listings"])
                except Exception as exc:  # enrichment must never break a run
                    db.rollback()
                    print(f"[enrich] search {search.id}: {type(exc).__name__}: {exc}")

                try:
                    p_stats = deals.notify_run(
                        db,
                        settings,
                        search,
                        fresh_for_search,
                        counts["changed_listings"],
                        enrich_first=False,
                    )
                    alerts_sent += int(p_stats.get("sent", 0))
                except Exception as exc:
                    db.rollback()
                    print(f"[notify] post-enrich alerts search {search.id}: {type(exc).__name__}: {exc}")

        run.alerts_sent = alerts_sent

        if unique and not blocked and not error:
            try:
                count_missing(db, search, unique)
            except Exception as exc:  # only a hint for the availability re-check
                db.rollback()
                print(f"[runner] missing-ad count, search {search.id}: {type(exc).__name__}: {exc}")

        if blocked and not unique:
            run.status = "blocked"
        elif unique or not error:
            run.status = "success"
        else:
            run.status = "failed"

        if trigger == "manual" and run.status == "success" and settings.telegram_enabled and search.notify_telegram:
            try:
                from ..notify import deals

                deals.send_scan_summary(db, settings, search, len(unique), len(fresh_for_search), None)
            except Exception as exc:  # a summary must never break a run
                print(f"[notify] summary for search {search.id}: {type(exc).__name__}: {exc}")
    except Exception as exc:  # keep the run row for the UI
        db.rollback()
        run = db.get(Run, run.id)
        run.status = "failed"
        run.error = f"{type(exc).__name__}: {exc}"
        error = run.error
    finally:
        run.datadome_blocked = run.status == "blocked"
        run.error = run.error or error
        run.finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
        search.last_run_at = run.finished_at
        search.last_run_status = run.status
        db.commit()
        progress.end_run(run_id, run.status, run.new_count or 0, run.results_total or 0, run.error or "")

    return run
