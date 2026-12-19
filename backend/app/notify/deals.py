"""Telegram deal desk: only fresh, verified, profitable ads reach the phone.

Pipeline per run (cheap checks first, paid calls last):
 1. free gate: active, not rejected by the screen, young enough, fresh, has an Algerian price, shippable
 2. free maths gate: conservative profit (verdict.compute_numbers) must clear the threshold
 3. Haiku verdict for the survivors only
 4. rank by profit x freshness, verify the top ones are still online, send, stop at the per-run cap
"""

from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import APP_URL
from ..intelligence import freshness, match, negotiation, verdict
from ..models import Listing, Search, SearchListing, Settings
from ..scraping import leboncoin
from . import telegram

ORDER = ["skip", "fair", "good", "great"]
EMOJI = {"great": "🔥", "good": "✅", "fair": "🟡", "skip": "⛔"}
PRICE_DROP_REALERT = 0.95  # re-alert when the price falls below 95 % of the last alerted price


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=False)


def _eur(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:,.0f} €".replace(",", " ")


def _signed(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:+,.0f} €".replace(",", " ")


def _dzd(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:,.0f} DA".replace(",", " ")


def _record_alert_latency(listing: Listing, sent_at: datetime) -> Optional[float]:
    """Compute and store alert_sent_at - ad_published_at (seconds) on the first alert."""
    pub = freshness.parse_paris(listing.first_publication_date or "")
    if pub is None:
        return listing.alert_latency_sec
    latency = round(max(0.0, (sent_at - pub).total_seconds()), 1)
    if listing.alert_latency_sec is None:
        listing.alert_latency_sec = latency
    return listing.alert_latency_sec


def _latency_badge(seconds: Optional[float]) -> str:
    if seconds is None:
        return ""
    if seconds < 90:
        return f"⚡ {max(1, round(seconds))}s after posting"
    if seconds < 3600:
        return f"⚡ {round(seconds / 60)} min after posting"
    return f"⚡ {seconds / 3600:.1f} h after posting"


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def in_quiet_hours(settings: Settings, now: Optional[datetime] = None) -> bool:
    start, end = settings.quiet_start_hour, settings.quiet_end_hour
    if start is None or end is None or start == end:
        return False
    hour = ((now or _now()) + timedelta(hours=1)).hour  # Algeria is UTC+1 all year
    return start <= hour < end if start < end else (hour >= start or hour < end)


def _spec_line(listing: Listing) -> str:
    specs = listing.specs or {}
    parts = [
        specs.get("cpu"),
        f"{specs['ram_gb']} GB RAM" if specs.get("ram_gb") else None,
        f"{specs['storage_gb']} GB" if specs.get("storage_gb") else None,
        specs.get("gpu"),
        f"{specs['screen_inches']}\"" if specs.get("screen_inches") else None,
        specs.get("brand") or listing.brand,
        specs.get("condition") or listing.condition,
        listing.city,
    ]
    return " · ".join(_esc(p) for p in parts if p)


def _ship_line(listing: Listing) -> str:
    return {"yes": "📦 ships (Leboncoin delivery)", "no": "🚫 pickup only"}.get(listing.ship_ok or "", "📦 shipping not stated")


def alert_buttons(listing: Listing) -> list[tuple[str, str]]:
    """Buttons under an alert; once you act on it they show what you did, with an Undo."""
    links = [
        ("Open ad", listing.url or ""),
        ("Open in app", f"{APP_URL}/listings/{listing.id}"),
        ("✍️ Message", f"cb:msg:{listing.id}"),
    ]
    done = {
        "contacted": "📨 Contacted",
        "bought": "✅ Bought",
        "skipped": "⏭ Skipped",
        "losing": "📉 Losing",
    }.get(listing.pipeline_status or "")
    if done:
        return links + [(f"{done} · Undo", f"cb:u:{listing.id}")]
    return links + [
        ("📨 Contacted", f"cb:p:c:{listing.id}"),
        ("✅ Bought", f"cb:p:b:{listing.id}"),
        ("📉 Losing", f"cb:p:l:{listing.id}"),
        ("⏭ Skip", f"cb:p:s:{listing.id}"),
    ]


def format_message(
    listing: Listing,
    result: dict[str, Any],
    verified: Optional[str] = None,
    previous_price: Optional[float] = None,
    search: Optional[Search] = None,
) -> str:
    n = result["numbers"]
    label = result["verdict"]
    info = freshness.compute(listing)
    online = {"active": "✅ still online (checked)", "unknown": "⚠️ availability not verified"}.get(verified or "", "")
    title = "📉 PRICE DROP" if previous_price else f"{EMOJI.get(label, '')} {label.upper()} DEAL".strip()
    if search is not None:
        from .browser import search_label

        title += f" · {search_label(search)}"
    lines = [
        f"<b>{_esc(title)}</b>",
        "",
        f"<b>{_esc(listing.subject)[:140]}</b>",
    ]
    spec = _spec_line(listing)
    if spec:
        lines.append(spec)
    lines += [
        "",
        f"💰 <b>Ask:</b> {_eur(n['ask_price_eur'])}"
        + (f" (was {_eur(previous_price)})" if previous_price else "")
        + f"  ·  <b>Landed:</b> {_eur(n['total_cost_eur'])} ({_dzd(n['total_cost_dzd'])})",
        f"🇩🇿 <b>Algeria:</b> {_dzd(n['dz_median_dzd'])} ≈ {_eur(n['dz_median_eur'])}"
        f"  ({n['dz_net_eur']:.0f} € net · {_esc(n['dz_confidence'] or '?')})",
        f"📈 <b>Profit:</b> {_signed(n['profit_eur'])} ({n['margin_pct']}%) expected"
        f"  ·  {_signed(n['profit_ask_eur'])} at ask  ·  <b>Max:</b> {_eur(result.get('max_buy_price_eur'))}",
        "",
        f"🕒 {_esc(freshness.age_label(info['age_hours']))}"
        + (f" ({_esc(_latency_badge(info['age_hours'] * 3600))})" if info.get("age_hours") is not None and info["age_hours"] < 1 else "")
        + f"  ·  {_ship_line(listing)}"
        + (f"  ·  {online}" if online else ""),
    ]
    flags = [f for f in (listing.risk_flags or []) if "positive" not in f][:4]
    if flags:
        lines.append("⚠️ " + _esc(" · ".join(flags)))
    if result.get("headline"):
        lines += ["", f"💬 <b>{_esc(result['headline'])}</b>"]
    if result.get("opinion") and result.get("source") == "ai":
        lines.append(f"🧠 {_esc(str(result['opinion'])[:230])}")
    return "\n".join(lines)[:1020]


def negotiation_text(db: Session, settings: Settings, listing: Listing, numbers: dict[str, Any]) -> str:
    """French opening message, copy-paste ready; the offer sits below the price we expect to settle at."""
    ask = float(listing.price_eur or 0)
    target = numbers["buy_price_eur"]
    offer = max(round(target * 0.97 / 5) * 5, round(ask * 0.8 / 5) * 5)
    offer = min(offer, ask)
    try:
        built = negotiation.build(db, settings, listing, tone="friendly", offer_override=offer, use_ai=False)
        return built["message_fr"]
    except Exception:
        return f"Bonjour, votre annonce « {listing.subject[:80]} » est-elle toujours disponible ? Je peux vous proposer {offer:.0f} €, paiement rapide. Merci."


def send_negotiation_message(
    db: Session,
    settings: Settings,
    listing: Listing,
    search: Optional[Search] = None,
    reply_to: Optional[int] = None,
) -> dict[str, Any]:
    """Generate and send the French negotiation message only when the user demands it."""
    from ..intelligence import target

    if target.has_target(search):
        text = _offer_text(db, settings, listing, target.offer_eur(search, listing))
    else:
        numbers = verdict.compute_numbers(settings, listing)
        if numbers is not None:
            text = negotiation_text(db, settings, listing, numbers)
        else:
            ask = float(listing.price_eur or 0)
            offer = round(ask * 0.9 / 5) * 5 if ask else 0.0
            text = _offer_text(db, settings, listing, offer)
    sent = telegram.send_message(
        settings,
        "✍️ <b>Negotiation message</b> (tap to copy):\n<code>" + _esc(text) + "</code>",
        reply_to=reply_to,
    )
    remember(db, listing, sent)
    db.commit()
    return sent


def _check_online(listing: Listing) -> str:
    """'active' | 'gone' | 'unknown' from the live ad page (one request, never raises)."""
    try:
        return leboncoin.check_ad_status(leboncoin.make_session(), listing.url or "")
    except Exception:
        return "unknown"


def _buyable(settings: Settings, listing: Listing, search: Optional[Search] = None) -> bool:
    """Free checks shared by every alert: on-search, live, priced in EUR, shippable, fresh, not sold."""
    if search is not None and match.hard_fail(search, listing):
        return False
    if listing.screen_skip or listing.gone_at is not None or listing.is_active is False or not listing.price_eur:
        return False
    if listing.ship_ok == "no" and not settings.alert_pickup_only:
        return False
    info = freshness.compute(listing)
    max_age = float(settings.max_ad_age_hours or freshness.FRESH_HOURS)
    if info["age_hours"] is not None and info["age_hours"] > max_age:
        return False
    return not freshness.sold_flags(listing)


def remember(db: Session, listing: Listing, result: dict[str, Any]) -> None:
    """Keep the id of a message sent about an ad, so it can be removed when the ad expires or disappears."""
    from ..models import TgMessage

    message = result.get("result") if result.get("ok") else None
    if isinstance(message, dict) and message.get("message_id"):
        db.add(TgMessage(listing_id=listing.id, message_id=int(message["message_id"]), is_photo="photo" in message, sent_at=_now()))


def _gate(settings: Settings, listing: Listing, realert: bool, search: Optional[Search] = None) -> bool:
    """Free checks. True when the ad may be considered for an alert."""
    if search is not None and match.hard_fail(search, listing):
        return False
    if listing.screen_skip or listing.gone_at is not None or listing.is_active is False:
        return False
    if (listing.pipeline_status or "") in ("bought", "shipped", "sold", "skipped", "losing"):
        return False
    if not listing.price_eur or not listing.dz_price_median_dzd:
        return False
    if not realert and listing.target_alerted_at is not None:
        return False  # already on your phone as an "at your price" alert
    if any("suspiciously" in f for f in (listing.risk_flags or [])):
        return False
    if listing.ship_ok == "no" and not settings.alert_pickup_only:
        return False
    info = freshness.compute(listing)
    max_age = float(settings.max_ad_age_hours or freshness.FRESH_HOURS)
    if info["age_hours"] is not None and info["age_hours"] > max_age:
        return False
    if freshness.sold_flags(listing):
        return False
    if realert:
        return bool(listing.price_alerted_eur) and listing.price_eur <= listing.price_alerted_eur * PRICE_DROP_REALERT
    return listing.notified_at is None


def notify_run(
    db: Session,
    settings: Settings,
    search: Search,
    new_listings: list[Listing],
    changed_listings: Optional[list[Listing]] = None,
    enrich_first: bool = True,
) -> dict[str, int]:
    """Send the best fresh deals of a run. A listing is alerted once, plus once more if its price drops."""
    stats = {"candidates": 0, "verdicts": 0, "sent": 0, "gone": 0, "quiet": 0}
    min_label = settings.notify_min_verdict if settings.notify_min_verdict in ORDER else "good"
    limit = max(1, int(settings.notify_max_per_run or 5))

    pool = [(listing, False) for listing in new_listings] + [
        (listing, True) for listing in (changed_listings or []) if listing.notified_at is not None
    ]
    if enrich_first:
        # An alert needs an Algerian price and an AI verdict, so the freshest new ads (max 5) get both first.
        # Ads of a product already in the price book only cost the verdict call.
        from ..intelligence import enrich

        try:
            stats["ai_checked"] = enrich.run_for(db, settings, search, [listing for listing, _ in pool])
        except Exception as exc:  # alerts still go out for ads that were already priced
            print(f"[notify] AI step failed: {type(exc).__name__}: {exc}")
    candidates = [(l, r) for l, r in pool if _gate(settings, l, r, search)]
    stats["candidates"] = len(candidates)

    # free maths gate -> paid verdict only for ads that already look profitable on conservative numbers
    scored: list[tuple[Listing, bool, dict[str, Any]]] = []
    for listing, realert in candidates:
        numbers = verdict.compute_numbers(settings, listing)
        if numbers is None or numbers["profit_ask_eur"] <= 0:
            continue
        if ORDER.index(verdict.label_for(numbers["margin_pct"], numbers["dz_confidence"])) < ORDER.index(min_label):
            continue
        try:
            # Scans never call a model: an ad that already has an AI verdict keeps it, others get the rule-based one.
            result = listing.ai_verdict if (listing.ai_verdict and listing.ai_verdict.get("numbers")) else verdict.apply(db, settings, listing, use_ai=False)
        except Exception:
            continue
        stats["verdicts"] += 1
        if ORDER.index(result["verdict"]) >= ORDER.index(min_label):
            scored.append((listing, realert, result))

    def rank(item: tuple[Listing, bool, dict[str, Any]]) -> float:
        listing, _, result = item
        return result["numbers"]["profit_eur"] * (0.5 + (listing.freshness_score or 50) / 200)

    scored.sort(key=rank, reverse=True)

    if in_quiet_hours(settings):
        stats["quiet"] = len(scored)  # keep them un-notified; they go out after quiet hours if still fresh
        return stats

    sent = 0
    checks = 0
    for listing, realert, result in scored:
        if sent >= limit or checks >= limit * 2:
            break
        checks += 1
        state = _check_online(listing)
        listing.last_checked_at = _now()
        if state == "gone":
            listing.is_active = False
            listing.gone_at = _now()
            listing.freshness_score = 0.0
            stats["gone"] += 1
            continue

        images = listing.images or []
        photo = images[0] if images and isinstance(images[0], str) else None
        previous = listing.price_alerted_eur if realert else None
        first = telegram.send_message(
            settings,
            format_message(listing, result, state, previous, search),
            photo_url=photo,
            buttons=alert_buttons(listing),
        )
        if not first["ok"]:
            print(f"[notify] telegram send failed: {first['error']}")
            break  # bad token/chat: stop spamming errors, retry next run
        remember(db, listing, first)
        sent_at = _now()
        listing.notified_at = sent_at
        listing.tg_seen_at = listing.tg_seen_at or sent_at  # already on your phone: not "new" in /deals
        listing.price_alerted_eur = listing.price_eur
        if not realert:
            _record_alert_latency(listing, sent_at)
        sent += 1
    stats["sent"] = sent
    db.commit()

    extra = len(scored) - sent - stats["gone"]
    if extra > 0 and sent:
        from .browser import search_label

        telegram.send_message(
            settings,
            f"➕ {extra} more good deal(s) in {_esc(search_label(search))}.",
            buttons=[("Go through them", f"cb:o:{search.id}:g")],
        )
    return stats


# --- "at / near your price" alerts: your own target range, plain maths ---


def target_message(listing: Listing, search: Search, rating: dict[str, Any], verified: str, previous: Optional[float]) -> str:
    from ..intelligence import target
    from .browser import search_label

    head = "📉 PRICE DROP · " + target.LABELS[rating["status"]] if previous else target.LABELS[rating["status"]]
    online = {"active": "✅ still online (checked)", "unknown": "⚠️ availability not verified"}.get(verified, "")
    lines = [
        f"<b>{_esc(head)}</b> · {_esc(search_label(search))}",
        "",
        f"<b>{_esc(listing.subject)[:140]}</b>",
    ]
    spec = _spec_line(listing)
    if spec:
        lines.append(spec)
    lines += [
        "",
        f"💰 <b>Asking:</b> {_eur(listing.price_eur)}" + (f" (was {_eur(previous)})" if previous else ""),
        f"🤝 {_esc(target.describe(rating))}",
    ]
    if listing.profit_ask_eur is not None:
        lines.append(f"📈 <b>Algeria resale:</b> {_signed(listing.profit_ask_eur)} at asking price")
    lines += [
        "",
        f"🕒 {_esc(freshness.age_label(freshness.age_hours(listing)))}  ·  {_ship_line(listing)}"
        + (f"  ·  {online}" if online else ""),
    ]
    flags = [f for f in (listing.risk_flags or []) if "positive" not in f][:3]
    if flags:
        lines.append("⚠️ " + _esc(" · ".join(flags)))
    return "\n".join(line for line in lines if line)[:1020]


def notify_targets(db: Session, settings: Settings, search: Search, limit: Optional[int] = None) -> dict[str, int]:
    """Alert ads at or near your own price range, cheapest expected price first. Every fresh ad of the search is
    considered, so ads held back by quiet hours go out afterwards. Once per ad, again after a 5 % price drop."""
    from ..intelligence import target

    stats = {"candidates": 0, "sent": 0, "gone": 0}
    if not target.has_target(search) or not settings.telegram_enabled or in_quiet_hours(settings):
        return stats
    limit = limit or max(1, int(settings.notify_max_per_run or 5))
    rows = db.execute(
        select(Listing).join(SearchListing, SearchListing.listing_id == Listing.id).where(SearchListing.search_id == search.id)
    ).scalars().all()
    pool = []
    for listing in rows:
        if not _buyable(settings, listing, search) or (listing.pipeline_status or "") in (*CLOSED_STATUSES, "losing"):
            continue
        rating = target.rate(search, listing)
        if not target.good(rating):
            continue
        dropped = bool(listing.target_alerted_eur) and listing.price_eur <= listing.target_alerted_eur * PRICE_DROP_REALERT
        if listing.target_alerted_at is not None and not dropped:
            continue
        if listing.target_alerted_at is None and listing.notified_at is not None:
            listing.target_alerted_at, listing.target_alerted_eur = listing.notified_at, listing.price_eur  # already sent
            continue
        pool.append((rating["expected_eur"], listing, rating, dropped))
    stats["candidates"] = len(pool)
    pool.sort(key=lambda item: item[0])

    checks = 0
    for _, listing, rating, dropped in pool:
        if stats["sent"] >= limit or checks >= limit * 2:
            break
        checks += 1
        state = _check_online(listing)
        listing.last_checked_at = _now()
        if state == "gone":
            listing.is_active, listing.gone_at, listing.freshness_score = False, _now(), 0.0
            stats["gone"] += 1
            continue
        previous = listing.target_alerted_eur if dropped else None
        first = telegram.send_message(
            settings, target_message(listing, search, rating, state, previous), photo_url=_photo(listing), buttons=alert_buttons(listing)
        )
        if not first["ok"]:
            print(f"[notify] target alert failed: {first['error']}")
            break
        remember(db, listing, first)
        sent_at = _now()
        listing.target_alerted_at = listing.tg_seen_at = sent_at
        listing.target_alerted_eur = listing.price_eur
        if not dropped:
            _record_alert_latency(listing, sent_at)
        stats["sent"] += 1
    db.commit()
    return stats


def _photo(listing: Listing) -> Optional[str]:
    images = listing.images or []
    return images[0] if images and isinstance(images[0], str) else None


def _offer_text(db: Session, settings: Settings, listing: Listing, offer: float) -> str:
    try:
        return negotiation.build(db, settings, listing, tone="friendly", offer_override=offer, use_ai=False)["message_fr"]
    except Exception:
        return (f"Bonjour, votre annonce « {listing.subject[:80]} » est-elle toujours disponible ? "
                f"Je peux vous proposer {offer:.0f} €, paiement rapide. Merci.")


# --- /deals command and scan summaries: free, they only read what is already stored ---

CLOSED_STATUSES = ("bought", "shipped", "sold", "skipped")


def fresh_pairs(
    db: Session, settings: Settings, search: Optional[Search] = None
) -> tuple[dict[int, tuple[Listing, Search]], int]:
    """Actionable fresh ads (with the search that found them), and how many pickup-only ones were left out."""
    query = (
        select(Listing, Search)
        .join(SearchListing, SearchListing.listing_id == Listing.id)
        .join(Search, Search.id == SearchListing.search_id)
        .order_by(Search.id)
    )
    if search is not None:
        query = query.where(Search.id == search.id)
    now = _now()
    max_age = float(settings.max_ad_age_hours or freshness.FRESH_HOURS)
    chosen: dict[int, tuple[Listing, Search]] = {}
    pickup: set[int] = set()
    for listing, owner in db.execute(query).all():
        if listing.id in chosen or listing.gone_at is not None or listing.is_active is False or listing.screen_skip:
            continue
        if (listing.pipeline_status or "") in CLOSED_STATUSES or not listing.price_eur:
            continue
        age = freshness.age_hours(listing, now)
        if (age is not None and age > max_age) or match.hard_fail(owner, listing):
            continue
        if listing.ship_ok == "no" and not settings.alert_pickup_only:
            pickup.add(listing.id)
            continue
        chosen[listing.id] = (listing, owner)
    return chosen, len(pickup - set(chosen))


def top_fresh(
    db: Session, settings: Settings, search: Optional[Search] = None, limit: int = 5, order: str = "newest"
) -> list[Listing]:
    """Actionable fresh ads, losing ones included. ``order``: "newest" first, or "profit" (priced ads first)."""
    now = _now()
    chosen = {lid: pair[0] for lid, pair in fresh_pairs(db, settings, search)[0].items()}

    def rank(listing: Listing) -> tuple[int, float]:
        age = freshness.age_hours(listing, now)
        if order == "newest":
            return (age is None, age or 0.0)
        numbers = verdict.compute_numbers(settings, listing)
        return (1, age or 0.0) if numbers is None else (0, -numbers["profit_ask_eur"])

    return sorted(chosen.values(), key=rank)[:limit]


def send_scan_summary(
    db: Session,
    settings: Settings,
    search: Search,
    checked: int,
    new: int,
    stats: Optional[dict[str, Any]] = None,
) -> bool:
    """A short note after a scan you started yourself."""
    from .browser import queue, search_label

    _, counts = queue(db, settings, search.id, "g")
    parts = [f"{checked} checked", f"{new} new"]
    if counts["new_target"]:
        parts.append(f"{counts['new_target']} at your price")
    if counts["new_good"]:
        parts.append(f"{counts['new_good']} good")
    lines = [f"📊 <b>{_esc(search_label(search))}</b>", " · ".join(parts)]
    best = top_fresh(db, settings, search, limit=1, order="profit")
    numbers = verdict.compute_numbers(settings, best[0]) if best else None
    if numbers:
        lines += ["", f"⭐ Best: {_esc(best[0].subject)[:60]} · {_eur(best[0].price_eur)} ({_signed(numbers['profit_ask_eur'])})"]
    elif best:
        lines += ["", "Fresh ads are waiting for an Algerian price."]
    else:
        lines += ["", "No fresh ad you could buy right now."]
    mode = "g" if counts["good"] else "a"
    return bool(telegram.send_message(settings, "\n".join(lines), buttons=[("Go through its deals", f"cb:o:{search.id}:{mode}")]).get("ok"))


def send_round_digest(db: Session, settings: Settings, searched: int, runs: list[Any]) -> bool:
    """One single organized message for the whole cycle, containing only searches with new or good offers."""
    if not settings.telegram_enabled or not (settings.telegram_chat_id or "").strip() or in_quiet_hours(settings):
        return False
    new = sum(int(run.new_count or 0) for run in runs)
    failed = searched - sum(1 for run in runs if run.status == "success")
    from .browser import queue, search_label

    by_search: dict[int, int] = {}
    for run in runs:
        if getattr(run, "search_id", None) is not None:
            by_search[run.search_id] = by_search.get(run.search_id, 0) + int(run.new_count or 0)

    updates: list[tuple[Search, int, dict[str, int]]] = []
    for search_id, new_ads in by_search.items():
        search = db.get(Search, search_id)
        if search is None:
            continue
        _, counts = queue(db, settings, search_id, "g")
        if not (new_ads > 0 or counts["new_good"] > 0 or counts["new_target"] > 0):
            continue
        updates.append((search, new_ads, counts))

    if not updates and not new and not failed:
        return False

    header = f"🔔 <b>Cycle update</b> · {searched} search{'' if searched == 1 else 'es'} checked"
    if new:
        header += f" · {new} new ad{'' if new == 1 else 's'}"
    if failed:
        header += f" · ⚠️ {failed} failed"
    lines = [header]
    buttons: list[tuple[str, str]] = []

    for search, new_ads, counts in updates:
        fire = "🎯 " if counts["new_target"] else "🔥 " if counts["new_good"] else "• "
        parts = []
        if counts["new_target"]:
            parts.append(f"{counts['new_target']} at your price")
        if counts["new_good"]:
            parts.append(f"{counts['new_good']} new good")
        if new_ads:
            parts.append(f"{new_ads} new")
        if counts["good"]:
            parts.append(f"{counts['good']} total good")
        lines.append("")
        lines.append(f"{fire}<b>{_esc(search_label(search))}</b>")
        lines.append("  " + " · ".join(parts))
        mode = "g" if counts["good"] else "a"
        badge = f"{counts['good']} good" if counts["good"] else f"{new_ads} new"
        buttons += [(f"{fire.strip()} {search_label(search)} · {badge}", f"cb:o:{search.id}:{mode}"), ("", telegram.ROW)]

    if not updates and (new or failed):
        best = top_fresh(db, settings, limit=1, order="profit")
        numbers = verdict.compute_numbers(settings, best[0]) if best else None
        if numbers:
            lines += ["", f"⭐ Best: {_esc(best[0].subject)[:60]} · {_eur(best[0].price_eur)} ({_signed(numbers['profit_ask_eur'])})"]

    buttons.append(("📋 All searches", "cb:m"))
    return bool(telegram.send_message(settings, "\n".join(lines), buttons=buttons).get("ok"))
