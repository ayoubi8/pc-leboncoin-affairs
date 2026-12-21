from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..intelligence import freshness, match, target
from ..logistics import landed
from ..models import Listing, Run, Search, SearchListing
from ..schemas import (
    ListingCard,
    QueryPreview,
    ResultsResponse,
    RunOut,
    SearchCreate,
    SearchOut,
    SearchUpdate,
)
from ..search.query_generator import generate_queries, wanted_gpu
from ..search.runner import run_search
from ..scraping.leboncoin import build_url
from .helpers import get_settings, listing_card, run_out, search_out

router = APIRouter(prefix="/api/searches", tags=["searches"])

SORT_KEYS = {
    "best_deal": "Best deal",
    "price_asc": "Lowest price",
    "price_desc": "Highest price",
    "ram_desc": "Most RAM",
    "match_desc": "Best hardware match",
    "acquisition_desc": "Best acquisition",
    "newest": "Newest",
    "landed_asc": "Lowest landed cost",
}


def _get_search(db: Session, search_id: int) -> Search:
    search = db.get(Search, search_id)
    if search is None:
        raise HTTPException(status_code=404, detail="Search not found")
    return search


def _norm_token(value: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]+", "", (value or "").lower())


def search_signature(search: Search) -> tuple:
    """Canonical identity of what a search hunts, ignoring formatting differences like 'i5-13420h' vs 'i5 13420h'."""
    gpu_val = _norm_token(wanted_gpu(search) or search.gpu)
    core = (
        (search.kind or "laptop").lower(),
        _norm_token(search.keyword),
        _norm_token(search.cpu),
        _norm_token(search.cpu_family),
        gpu_val,
        search.ram_min,
        search.storage_min,
        _norm_token(search.brand),
        _norm_token(search.condition),
        search.price_min,
        search.price_max,
        search.screen_min,
        search.screen_max,
    )
    if any(core[1:]):
        return core
    queries = tuple(_norm_token(q.text) for q in generate_queries(search))
    return core + (queries,)


def find_duplicate_search(db: Session, candidate: Search, exclude_id: Optional[int] = None) -> Optional[Search]:
    """Return an existing search with active cycles that hunts the same product/criteria, if any."""
    sig = search_signature(candidate)
    query = select(Search).where(Search.auto_check_enabled.is_(True)).order_by(Search.id)
    if exclude_id is not None:
        query = query.where(Search.id != exclude_id)
    for existing in db.execute(query).scalars().all():
        if search_signature(existing) == sig:
            return existing
    return None


def _spawn_initial_run(db: Session, search_id: int) -> bool:
    """Kick off a background initial scan for a newly created search without blocking the HTTP response."""
    import threading

    from .. import progress
    from ..config import SERVERLESS
    from ..db import SessionLocal

    if SERVERLESS:
        return False
    bind = db.get_bind()
    url = getattr(bind, "url", None)
    if url is not None and str(getattr(url, "database", "") or "") in ("", ":memory:"):
        return False
    if any(r["search_id"] == search_id for r in progress.running()):
        return False

    def work() -> None:
        with SessionLocal() as session:
            try:
                run_search(session, search_id, trigger="initial", pages=2, delay=3.5)
            except Exception as exc:
                print(f"[initial-run] search {search_id}: {type(exc).__name__}: {exc}")

    threading.Thread(target=work, daemon=True, name=f"initial-run-{search_id}").start()
    return True


@router.get("", response_model=list[SearchOut])
def list_searches(db: Session = Depends(get_db)) -> list[SearchOut]:
    searches = db.execute(select(Search).order_by(Search.created_at.desc())).scalars().all()
    return [search_out(db, search) for search in searches]


@router.post("", response_model=SearchOut, status_code=201)
def create_search(
    payload: SearchCreate,
    force: bool = Query(False),
    run_now: bool = Query(True),
    db: Session = Depends(get_db),
) -> SearchOut:
    from ..scheduler import current_slot

    search = Search(**payload.model_dump())
    if not force:
        existing = find_duplicate_search(db, search)
        if existing is not None:
            raise HTTPException(
                status_code=409,
                detail=f'Duplicate search: "{existing.name}" (#{existing.id}) is already running on a {existing.interval} cycle.',
            )
    if search.auto_check_enabled:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        search.last_cycle_slot = current_slot(now, search.interval)
    db.add(search)
    db.commit()
    db.refresh(search)
    if run_now:
        _spawn_initial_run(db, search.id)
    return search_out(db, search)


@router.get("/{search_id}", response_model=SearchOut)
def read_search(search_id: int, db: Session = Depends(get_db)) -> SearchOut:
    return search_out(db, _get_search(db, search_id))


@router.patch("/{search_id}", response_model=SearchOut)
def update_search(search_id: int, payload: SearchUpdate, db: Session = Depends(get_db)) -> SearchOut:
    from ..scheduler import current_slot

    search = _get_search(db, search_id)
    changes = payload.model_dump(exclude_unset=True)
    interval_changed = "interval" in changes and changes["interval"] != search.interval
    just_enabled = changes.get("auto_check_enabled") is True and not search.auto_check_enabled
    for field, value in changes.items():
        setattr(search, field, value)
    if search.auto_check_enabled and (interval_changed or just_enabled):
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        search.last_cycle_slot = current_slot(now, search.interval)
    db.commit()
    db.refresh(search)
    return search_out(db, search)


@router.delete("/{search_id}", status_code=204)
def delete_search(search_id: int, db: Session = Depends(get_db)) -> Response:
    search = _get_search(db, search_id)
    db.delete(search)
    db.commit()
    return Response(status_code=204)


@router.post("/{search_id}/run", response_model=RunOut)
def trigger_run(
    search_id: int,
    pages: int = Query(3, ge=1, le=10),
    delay: float = Query(1.5, ge=0, le=30),
    db: Session = Depends(get_db),
) -> dict:
    search = _get_search(db, search_id)
    run = run_search(db, search.id, trigger="manual", pages=pages, delay=delay)
    return run_out(db, run, search.name)


@router.post("/{search_id}/run-async")
def trigger_run_async(
    search_id: int,
    pages: int = Query(3, ge=1, le=10),
    delay: float = Query(1.5, ge=0, le=30),
    db: Session = Depends(get_db),
) -> dict:
    """Start a scan in the background and return at once; progress is read from /api/live.

    Serverless hosts cannot keep a thread alive after the response, so there the scan
    runs inline (same behaviour as the blocking endpoint)."""
    import threading

    from .. import progress
    from ..config import SERVERLESS
    from ..db import SessionLocal

    search = _get_search(db, search_id)
    if any(r["search_id"] == search.id for r in progress.running()):
        return {"started": False, "already_running": True}

    def work() -> None:
        with SessionLocal() as session:
            try:
                run_search(session, search_id, trigger="manual", pages=pages, delay=delay)
            except Exception as exc:  # the run row records the failure
                print(f"[run-async] search {search_id}: {type(exc).__name__}: {exc}")

    if SERVERLESS:
        work()
        return {"started": True, "already_running": False, "finished": True}
    threading.Thread(target=work, daemon=True, name=f"run-{search_id}").start()
    return {"started": True, "already_running": False}


@router.get("/{search_id}/runs", response_model=list[RunOut])
def list_runs(search_id: int, db: Session = Depends(get_db)) -> list[dict]:
    search = _get_search(db, search_id)
    runs = db.execute(
        select(Run).where(Run.search_id == search_id).order_by(Run.started_at.desc()).limit(50)
    ).scalars().all()
    return [run_out(db, run, search.name) for run in runs]


def _latest_run_id(db: Session, search_id: int) -> Optional[int]:
    return db.execute(
        select(Run.id).where(Run.search_id == search_id).order_by(Run.id.desc()).limit(1)
    ).scalar_one_or_none()


@router.post("/{search_id}/enrich")
def start_enrich(
    search_id: int,
    auto: bool = Query(True, description="true when the page triggers it by itself (rate limited)"),
    limit: int = Query(5, ge=1, le=5),
    db: Session = Depends(get_db),
) -> dict:
    """Run the AI steps (specs, Algerian price, verdict) on the first 5 ads that still need them."""
    from ..config import SERVERLESS
    from ..intelligence import enrich

    search = _get_search(db, search_id)
    return enrich.start(db, search, get_settings(db), auto=auto, limit=limit, inline=SERVERLESS)


@router.post("/{search_id}/alert-now")
def alert_now(search_id: int, db: Session = Depends(get_db)) -> dict:
    """Send the best fresh deals of this search to Telegram right now.

    Takes the ads of the search that are still online, under the max age and never alerted, prices and
    judges the freshest 5 that need it, then sends the ones that pass the usual alert rules.
    """
    from ..notify import deals

    search = _get_search(db, search_id)
    settings = get_settings(db)
    if not settings.telegram_enabled or not (settings.telegram_chat_id or "").strip():
        raise HTTPException(status_code=400, detail="Telegram is not set up: enable it and link a chat in Settings.")

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    max_age = float(settings.max_ad_age_hours or freshness.FRESH_HOURS)
    rows = db.execute(
        select(Listing).join(SearchListing, SearchListing.listing_id == Listing.id).where(SearchListing.search_id == search.id)
    ).scalars().all()
    fresh = []
    for listing in rows:
        if listing.notified_at is not None or listing.gone_at is not None or listing.is_active is False:
            continue
        age = freshness.age_hours(listing, now)
        if age is not None and age > max_age:
            continue
        fresh.append(listing)

    stats = deals.notify_run(db, settings, search, fresh) if fresh else {"sent": 0}
    stats["fresh"] = len(fresh)
    stats["min_verdict"] = settings.notify_min_verdict or "good"
    return stats


@router.get("/{search_id}/enrich")
def enrich_status(search_id: int, db: Session = Depends(get_db)) -> dict:
    from ..intelligence import enrich

    _get_search(db, search_id)
    return enrich.summary(search_id)


@router.get("/{search_id}/results", response_model=ResultsResponse)
def search_results(
    search_id: int,
    sort: str = Query("best_deal"),
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    min_ram: Optional[int] = None,
    min_storage: Optional[int] = None,
    brand: str = "",
    condition: str = "",
    city: str = "",
    screen_min: Optional[float] = None,
    screen_max: Optional[float] = None,
    hide_missing_specs: bool = False,
    new_only: bool = False,
    new_within: str = "24h",
    good_only: bool = False,
    target_only: bool = False,
    relevant_only: bool = False,
    hide_gone: bool = True,
    max_age_hours: Optional[int] = None,
    db: Session = Depends(get_db),
) -> ResultsResponse:
    search = _get_search(db, search_id)

    # "New" = first linked to this search recently (SearchListing.found_at is set once).
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    badge_cutoff = now - timedelta(hours=24)
    if new_within == "last_run":
        run_started = db.execute(
            select(Run.started_at).where(Run.search_id == search.id).order_by(Run.id.desc()).limit(1)
        ).scalar_one_or_none()
        filter_cutoff = run_started or now
    else:
        filter_cutoff = now - timedelta(days=7 if new_within == "7d" else 1)

    rows = db.execute(
        select(SearchListing, Listing)
        .join(Listing, Listing.id == SearchListing.listing_id)
        .where(SearchListing.search_id == search.id)
    ).all()

    cards: list[ListingCard] = []
    listing_by_id: dict[int, Listing] = {}
    for link, listing in rows:
        specs = listing.specs or {}
        if min_price is not None and (listing.price_eur is None or listing.price_eur < min_price):
            continue
        if max_price is not None and (listing.price_eur is None or listing.price_eur > max_price):
            continue
        if min_ram is not None and (specs.get("ram_gb") or 0) < min_ram:
            continue
        if min_storage is not None and (specs.get("storage_gb") or 0) < min_storage:
            continue
        if brand and brand.lower() not in str(specs.get("brand") or listing.brand or "").lower():
            continue
        if condition and condition.lower() not in str(specs.get("condition") or listing.condition or "").lower():
            continue
        if city and city.lower() not in (listing.city or "").lower():
            continue
        if screen_min is not None and (specs.get("screen_inches") or 0) < screen_min:
            continue
        if screen_max is not None and (specs.get("screen_inches") or 0) > screen_max:
            continue
        if hide_missing_specs and not specs.get("cpu"):
            continue
        if hide_gone and (listing.gone_at is not None or listing.is_active is False):
            continue
        if max_age_hours is not None:
            age = freshness.age_hours(listing, now)
            if age is not None and age > max_age_hours:
                continue
        if relevant_only and match.hard_fail(search, listing):
            continue
        found = link.found_at
        if new_only and not (found and found >= filter_cutoff):
            continue
        rating = target.rate(search, listing)
        if target_only and not target.good(rating):
            continue
        if good_only:
            label = listing.ai_verdict_label or listing.deal_label
            if label not in ("great", "good", "excellent") and not target.good(rating):
                continue
        is_new = bool(found and found >= badge_cutoff)
        card = listing_card(listing, found_at=link.found_at, is_new=is_new)
        if rating:
            card.target_status, card.target_expected_eur, card.target_note = rating["status"], rating["expected_eur"], target.describe(rating)
        cards.append(card)
        listing_by_id[listing.id] = listing

    landed_totals: dict[int, float] = {}
    if sort == "landed_asc":
        settings = get_settings(db)
        for card in cards:
            listing = listing_by_id.get(card.id)
            if listing is None or not listing.price_eur:
                continue
            specs = listing.specs or {}
            kind = "gpu" if specs.get("gpu") and not specs.get("cpu") and not specs.get("ram_gb") else "laptop"
            landed_totals[card.id] = landed.compute(settings, listing.price_eur, kind=kind, specs=listing.specs)["total_eur"]

    def sort_key(card: ListingCard):
        if sort == "price_asc":
            return (card.price_eur is None, card.price_eur or 0)
        if sort == "price_desc":
            return (card.price_eur is None, -(card.price_eur or 0))
        if sort == "ram_desc":
            return (card.specs.get("ram_gb") is None, -(card.specs.get("ram_gb") or 0))
        if sort == "match_desc":
            return (card.match_score is None, -(card.match_score or 0))
        if sort == "acquisition_desc":
            return (card.acquisition_score is None, -(card.acquisition_score or 0))
        if sort == "opportunity":  # conservative profit weighted by how fresh the ad is
            if card.ai_profit_eur is None:
                return (True, -(card.freshness_score or 0))  # not priced yet: freshest first
            return (False, -(card.ai_profit_eur * (0.5 + (card.freshness_score or 50) / 200)))
        if sort == "profit_desc":
            return (card.ai_profit_eur is None, -(card.ai_profit_eur or 0))
        if sort == "newest":
            return (card.age_hours is None, card.age_hours or 0)  # by publication date on Leboncoin
        if sort == "landed_asc":
            total = landed_totals.get(card.id)
            return (total is None, total or 0)
        return (card.deal_score is None, -(card.deal_score or 0), card.price_eur or 0)

    cards.sort(key=sort_key)

    return ResultsResponse(
        search_id=search.id,
        search_name=search.name,
        total=len(cards),
        returned=len(cards),
        sort=sort,
        items=cards,
    )


@router.get("/{search_id}/preview-queries", response_model=QueryPreview)
def preview_queries(search_id: int, db: Session = Depends(get_db)) -> QueryPreview:
    search = _get_search(db, search_id)
    queries = generate_queries(search)
    return QueryPreview(
        queries=[query.text for query in queries],
        leboncoin_urls=[
            build_url(
                query.text,
                1,
                query.params.get("category", ""),
                query.params.get("price_min"),
                query.params.get("price_max"),
                shippable=bool(query.params.get("shippable")),
                owner_type=query.params.get("owner_type", ""),
            )
            for query in queries
        ],
    )


@router.get("/{search_id}/export.csv")
def export_csv(search_id: int, db: Session = Depends(get_db)) -> Response:
    search = _get_search(db, search_id)
    rows = db.execute(
        select(SearchListing, Listing)
        .join(Listing, Listing.id == SearchListing.listing_id)
        .where(SearchListing.search_id == search.id)
        .order_by(Listing.deal_score.desc())
    ).all()

    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow([
        "subject", "price_eur", "city", "brand", "condition", "cpu", "cpu_family",
        "ram_gb", "storage_gb", "gpu", "screen_inches", "deal_score", "deal_label",
        "match_score", "acquisition_score", "market_median_eur", "url", "found_at",
    ])
    for link, listing in rows:
        specs = listing.specs or {}
        writer.writerow([
            listing.subject,
            listing.price_eur,
            listing.city,
            specs.get("brand") or listing.brand,
            specs.get("condition") or listing.condition,
            specs.get("cpu"),
            specs.get("cpu_family"),
            specs.get("ram_gb"),
            specs.get("storage_gb"),
            specs.get("gpu"),
            specs.get("screen_inches"),
            listing.deal_score,
            listing.deal_label,
            listing.match_score,
            listing.acquisition_score,
            listing.market_median_eur,
            listing.url,
            link.found_at.isoformat() if link.found_at else "",
        ])

    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", search.name).strip("-") or f"search-{search.id}"
    return Response(
        content="\ufeff" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{slug}.csv"'},
    )
