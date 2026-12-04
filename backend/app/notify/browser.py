"""Telegram deal browser.

/deals lists your searches with their good and unseen deals. Tapping one opens a single card that changes in
place with Next / Prev, so you go through a search's best deals one by one without filling the chat.

Button data carries everything needed (search, current ad, mode), so nothing is lost when the bot restarts:
  m                    the search menu
  o:<search>:<mode>    open a search at its first unseen deal (search 0 = all searches)
  n / b:<search>:<ad>:<mode>  next / previous
  k / c / y:<search>:<ad>:<mode>  skip / contacted / bought
Modes: g = good deals, l = losing/other fresh ads, f = favorites, a = all fresh ads.
"""

from __future__ import annotations

import html
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from datetime import timedelta

from ..intelligence import freshness, target, verdict
from ..models import Listing, Search, Settings
from . import deals, pipeline, telegram

ROW = ("", telegram.ROW)
ACTIONS = {"k": "skipped", "c": "contacted", "y": "bought", "l": "losing", "g": "good"}
STATUS_LINE = {
    "contacted": "📨 You contacted the seller",
    "bought": "✅ Marked as bought",
    "skipped": "🗑 Deleted",
    "losing": "📉 In losing list",
    "good": "📈 Moved to good deals",
}


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=False)


def search_label(search: Optional[Search]) -> str:
    """A readable name: the searched card or CPU says more than names like "pc portable"."""
    if search is None:
        return "All searches"
    what = " ".join(x for x in ((search.gpu or "").strip(), (search.cpu or "").strip()) if x)
    return (what.upper() if search.gpu else what) or search.name or f"Search {search.id}"


SESSION = timedelta(minutes=30)  # an ad seen in the last 30 minutes keeps its place while you browse


def _unseen(listing: Listing, now) -> bool:
    return listing.tg_seen_at is None or now - listing.tg_seen_at < SESSION


def queue(
    db: Session, settings: Settings, search_id: int, mode: str = "g"
) -> tuple[list[tuple[Listing, Search, Optional[dict[str, Any]]]], dict[str, int]]:
    """The ads of a search in browsing order, and counts of what was left out.

    New offers first: ads at or near your own price (cheapest expected price first), then ads with a resale
    profit (best first); then the ones you have already seen, in the same order. Mode "g" keeps only those two
    kinds; mode "a" adds losing and unpriced ads at the end.
    """
    search = db.get(Search, search_id) if search_id else None
    pairs, pickup = deals.fresh_pairs(db, settings, search)
    now = deals._now()
    rows = []
    for listing, owner in pairs.values():
        rows.append((listing, owner, verdict.compute_numbers(settings, listing)))

    def demoted(row) -> bool:
        return (row[0].pipeline_status or "") == "losing"

    def promoted(row) -> bool:
        return (row[0].pipeline_status or "") == "good"

    def in_target(row) -> bool:
        return target.good(target.rate(row[1], row[0]))

    def profitable(row) -> bool:
        return row[2] is not None and row[2]["profit_ask_eur"] > 0

    def is_good_row(row) -> bool:
        return not demoted(row) and (promoted(row) or in_target(row) or profitable(row))

    good = [r for r in rows if is_good_row(r)]
    losing_rows = [r for r in rows if not is_good_row(r)]
    fav_rows = [r for r in rows if bool(r[0].is_favorite)]
    losing = sum(1 for r in losing_rows if demoted(r) or (r[2] is not None and r[2]["profit_ask_eur"] <= 0 and not in_target(r)))
    unpriced = sum(1 for r in losing_rows if not demoted(r) and r[2] is None and not in_target(r))

    def rank(row: tuple[Listing, Search, Optional[dict[str, Any]]]) -> tuple[int, int, float, float]:
        listing, owner, numbers = row
        age = freshness.age_hours(listing, now)
        age = age if age is not None else 1e9
        if demoted(row):
            return (2, 2, -(numbers["profit_ask_eur"] if numbers is not None else -1e9), age)
        seen = 0 if _unseen(listing, now) else 1
        rating = target.rate(owner, listing)
        if target.good(rating):
            return (seen, 0, rating["expected_eur"], age)
        if promoted(row) or (numbers is not None and numbers["profit_ask_eur"] > 0):
            return (seen, 1, -(numbers["profit_ask_eur"] if numbers is not None else 0.0), age)
        if numbers is not None:
            return (2, 2, -numbers["profit_ask_eur"], age)
        return (2, 3, 0.0, age)

    if mode == "g":
        chosen = good
    elif mode == "l":
        chosen = losing_rows
    elif mode == "f":
        chosen = fav_rows
    else:
        chosen = rows
    chosen.sort(key=rank)
    targeted = [r for r in rows if in_target(r)]
    counts = {"good": len(good), "losing": losing, "unpriced": unpriced, "pickup": pickup,
              "favorites": len(fav_rows),
              "target": len(targeted), "new_target": sum(1 for r in targeted if r[0].tg_seen_at is None),
              "new_good": sum(1 for r in good if r[0].tg_seen_at is None),
              "new": sum(1 for r in rows if r[0].tg_seen_at is None)}
    return chosen, counts


def menu(db: Session, settings: Settings) -> tuple[str, list[tuple[str, str]]]:
    searches = db.execute(select(Search).order_by(Search.id)).scalars().all()
    lines = ["📋 <b>Your searches</b>", "Tap one: new offers at your price come first, then the best profits.", ""]
    buttons: list[tuple[str, str]] = []
    total_good = 0
    for search in searches:
        _, counts = queue(db, settings, search.id, "g")
        total_good += counts["good"]
        fire = "🎯 " if counts["new_target"] else "🔥 " if counts["new_good"] else ""
        at_price = f"{counts['target']} at your price ({counts['new_target']} new) · " if target.has_target(search) else ""
        lines.append(
            f"{fire}<b>{_esc(search_label(search))}</b>: {at_price}{counts['good']} good ({counts['new_good']} new) · "
            f"{counts['new']} unseen ads"
            + (f" · {counts['unpriced']} not priced yet" if counts["unpriced"] else "")
        )
        short = f"{counts['target']} at price · " if target.has_target(search) else ""
        buttons += [(f"{fire}{search_label(search)} · {short}{counts['good']} good · {counts['new']} new", f"cb:o:{search.id}:g"), ROW]
    if not searches:
        lines.append("No search yet. Create one in the app.")
    _, all_counts = queue(db, settings, 0, "f")
    buttons.append((f"⭐ Best of all searches ({total_good})", "cb:o:0:g"))
    buttons.append((f"💛 Favorites ({all_counts['favorites']})", "cb:o:0:f"))
    lines += ["", "Good = at or near your price, or a profit when you pay the asking price. Pickup-only ads are left out."]
    return "\n".join(lines), buttons


def card(
    settings: Settings, listing: Listing, owner: Optional[Search], numbers: Optional[dict[str, Any]], position: str
) -> str:
    label = listing.ai_verdict_label if listing.ai_verdict_label in deals.ORDER else ""
    if not label and numbers:
        label = verdict.label_for(numbers["margin_pct"], numbers["dz_confidence"])
    new = " · 🆕" if listing.tg_seen_at is None else ""
    fav = " · 💛" if listing.is_favorite else ""
    rating = target.rate(owner, listing)
    head = target.LABELS[rating["status"]] if target.good(rating) else f"{deals.EMOJI.get(label, '⏳')} {label.upper() or 'NOT PRICED'}"
    lines = [
        f"<b>{_esc(head)}</b> · {position} · {_esc(search_label(owner))}{new}{fav}",
        "",
        f"<b>{_esc(listing.subject)[:100]}</b>",
    ]
    spec = deals._spec_line(listing)
    if spec:
        lines.append(spec[:160])
    lines.append("")
    if rating:
        lines.append(f"🤝 {_esc(target.describe(rating))}")
    if numbers:
        lines += [
            f"💰 <b>Ask:</b> {deals._eur(listing.price_eur)}  ·  <b>Landed:</b> {deals._eur(numbers['total_cost_ask_eur'])}",
            f"🇩🇿 <b>Algeria:</b> {deals._dzd(numbers['dz_median_dzd'])} ({_esc(numbers['dz_confidence'] or '?')})",
            f"📈 <b>Profit:</b> {deals._signed(numbers['profit_ask_eur'])} ({numbers['margin_ask_pct']}%) at ask"
            f"  ·  <b>Max:</b> {deals._eur(numbers['max_buy_for_good_eur'])}",
        ]
    else:
        lines.append(f"💰 <b>Ask:</b> {deals._eur(listing.price_eur)} · no Algerian price yet")
    lines += [
        "",
        f"🕒 {_esc(freshness.age_label(freshness.age_hours(listing)))}  ·  {deals._ship_line(listing)}",
    ]
    flags = [f for f in (listing.risk_flags or []) if "positive" not in f][:2]
    if flags:
        lines.append("⚠️ " + _esc(" · ".join(flags))[:200])
    if listing.pipeline_status in STATUS_LINE:
        lines.append(STATUS_LINE[listing.pipeline_status])
    return "\n".join(lines)[:1020]


def _card_buttons(listing: Listing, search_id: int, mode: str, is_good: bool = False) -> list[tuple[str, str]]:
    ref = f"{search_id}:{listing.id}:{mode}"
    status = listing.pipeline_status or ""
    toggle = ("📉 Losing list", f"cb:o:{search_id}:l") if mode == "g" else ("🔥 Good deals", f"cb:o:{search_id}:g")
    move_btn = (
        ("📉 Move to Losing", f"cb:l:{ref}")
        if (is_good or (mode == "g" and status != "losing"))
        else ("📈 Move to Good", f"cb:g:{ref}")
    )
    fav_btn = ("💛 Favorited ✓" if listing.is_favorite else "💛 Favorite", f"cb:f:{ref}")
    return [
        ("Open ad", listing.url or ""), ("✍️ Message", f"cb:msg:{listing.id}"), ROW,
        ("◀ Prev", f"cb:b:{ref}"), ("Next ▶", f"cb:n:{ref}"), ROW,
        move_btn, fav_btn, ROW,
        ("🗑 Delete", f"cb:k:{ref}"),
        ("📨 Contacted ✓" if status == "contacted" else "📨 Contacted", f"cb:c:{ref}"),
        ("✅ Bought ✓" if status == "bought" else "✅ Bought", f"cb:y:{ref}"), ROW,
        ("↩ Searches", "cb:m"), toggle,
    ]


def _empty(db: Session, settings: Settings, search_id: int, mode: str) -> tuple[str, list[tuple[str, str]]]:
    _, counts = queue(db, settings, search_id, "a")
    name = search_label(db.get(Search, search_id) if search_id else None)
    if mode == "f":
        return (
            "💛 <b>Favorites</b>: no saved products yet.\nTap <b>💛 Favorite</b> on any offer to add it here.",
            [("↩ Searches", "cb:m"), ("⭐ Best deals", "cb:o:0:g")],
        )
    if mode == "l":
        return (
            f"<b>{_esc(name)}</b>: no losing or unpriced ads right now.",
            [("↩ Searches", "cb:m"), ("🔥 Good deals", f"cb:o:{search_id}:g")],
        )
    hidden = []
    if counts["losing"]:
        hidden.append(f"{counts['losing']} losing")
    if counts["unpriced"]:
        hidden.append(f"{counts['unpriced']} not priced yet")
    if counts["pickup"]:
        hidden.append(f"{counts['pickup']} pickup-only")
    text = (f"✅ <b>{_esc(name)}</b>: nothing at your price or with a profit right now." if mode == "g" else f"<b>{_esc(name)}</b>: no fresh ad right now.")
    if hidden:
        text += "\nLeft out: " + ", ".join(hidden) + " ad(s)."
    buttons = [("↩ Searches", "cb:m")]
    if mode == "g" and (counts["losing"] or counts["unpriced"]):
        buttons.append(("📉 Losing list", f"cb:o:{search_id}:l"))
    return text, buttons


def _put(settings: Settings, message: Optional[dict[str, Any]], text: str, photo: Optional[str], buttons: list[tuple[str, str]]) -> None:
    """Show ``text`` in place of ``message`` when Telegram allows it, otherwise as a new message (the old one goes)."""
    if message and message.get("message_id"):
        result = telegram.edit_card(settings, int(message["message_id"]), text, photo, buttons, is_photo=bool(message.get("photo")))
        if result["ok"] or "not modified" in result.get("error", ""):
            return
        telegram.delete_message(settings, int(message["message_id"]))
    telegram.send_message(settings, text, photo_url=photo, buttons=buttons)


def _photo(listing: Listing) -> Optional[str]:
    images = listing.images or []
    return images[0] if images and isinstance(images[0], str) else None


def show(db: Session, settings: Settings, message: Optional[dict[str, Any]], search_id: int, mode: str, index: int) -> None:
    rows, _ = queue(db, settings, search_id, mode)
    if not rows:
        text, buttons = _empty(db, settings, search_id, mode)
        _put(settings, message, text, None, buttons)
        return
    index = max(0, min(index, len(rows) - 1))
    listing, owner, numbers = rows[index]
    _show_one(db, settings, message, listing, owner, numbers, f"{index + 1}/{len(rows)}", search_id, mode)


def _show_one(db, settings, message, listing, owner, numbers, position, search_id, mode) -> None:
    status = listing.pipeline_status or ""
    is_good = status != "losing" and (
        status == "good" or target.good(target.rate(owner, listing)) or (numbers is not None and numbers["profit_ask_eur"] > 0)
    )
    _put(
        settings,
        message,
        card(settings, listing, owner, numbers, position),
        _photo(listing),
        _card_buttons(listing, search_id, mode, is_good=is_good),
    )
    if listing.tg_seen_at is None:
        listing.tg_seen_at = deals._now()
        db.commit()


def send_menu(db: Session, settings: Settings, message: Optional[dict[str, Any]] = None) -> None:
    text, buttons = menu(db, settings)
    _put(settings, message, text, None, buttons)


def open_search(db: Session, settings: Settings, search_id: int, mode: str = "g", message: Optional[dict[str, Any]] = None) -> None:
    """Start at the first unseen deal for Good Deals; always start at 1/N for Losing, Favorites, and All."""
    rows, _ = queue(db, settings, search_id, mode)
    start = next((i for i, row in enumerate(rows) if row[0].tg_seen_at is None), 0) if mode == "g" else 0
    show(db, settings, message, search_id, mode, start)


def _position(rows: list[tuple[Listing, Search, Any]], listing_id: int) -> Optional[int]:
    return next((i for i, row in enumerate(rows) if row[0].id == listing_id), None)


def handle(db: Session, settings: Settings, data: str, message: Optional[dict[str, Any]]) -> str:
    """Handle a browser button. Returns a short note for Telegram's pop-up ("" for none)."""
    parts = data.split(":")
    kind = parts[0]
    if kind == "m":
        send_menu(db, settings, message)
        return ""
    if kind == "o" and len(parts) == 3:
        open_search(db, settings, int(parts[1]), parts[2], message)
        return ""
    if len(parts) != 4:
        return "Unknown button"
    search_id, listing_id, mode = int(parts[1]), int(parts[2]), parts[3]
    rows, _ = queue(db, settings, search_id, mode)
    here = _position(rows, listing_id)

    if kind in ("n", "b"):
        if here is None:
            show(db, settings, message, search_id, mode, 0)
            return ""
        target = here + (1 if kind == "n" else -1)
        if target < 0 or target >= len(rows):
            return "That was the last one" if kind == "n" else "This is the first one"
        show(db, settings, message, search_id, mode, target)
        return ""

    if kind == "f":
        listing = db.get(Listing, listing_id)
        if listing is None:
            return "Ad not found"
        listing.is_favorite = not bool(listing.is_favorite)
        db.commit()
        if mode == "f" and not listing.is_favorite:
            show(db, settings, message, search_id, mode, here or 0)
            return "Removed from Favorites"
        rows, _ = queue(db, settings, search_id, mode)
        here = _position(rows, listing_id)
        numbers = verdict.compute_numbers(settings, listing)
        owner = db.get(Search, search_id) if search_id else (rows[here][1] if here is not None else None)
        position = f"{here + 1}/{len(rows)}" if here is not None else "—"
        _show_one(db, settings, message, listing, owner, numbers, position, search_id, mode)
        return "Added to Favorites 💛" if listing.is_favorite else "Removed from Favorites"

    if kind in ACTIONS:
        listing = db.get(Listing, listing_id)
        if listing is None:
            return "Ad not found"
        status = ACTIONS[kind]
        if kind in ("c", "y") and listing.pipeline_status == status:
            status = ""  # tapping Contacted / Bought again removes the mark
        if kind == "k":
            listing.is_favorite = False
        pipeline.set_status(db, settings, listing, status)
        if kind == "k":
            show(db, settings, message, search_id, mode, here or 0)
            return "Deleted (returns if price changes)"
        if (kind == "l" and mode == "g") or (kind == "g" and mode == "l"):
            show(db, settings, message, search_id, mode, here or 0)
            return "Moved to Losing list" if kind == "l" else "Moved to Good list"
        rows, _ = queue(db, settings, search_id, mode)
        here = _position(rows, listing_id)
        numbers = verdict.compute_numbers(settings, listing)
        owner = db.get(Search, search_id) if search_id else (rows[here][1] if here is not None else None)
        position = f"{here + 1}/{len(rows)}" if here is not None else "—"
        _show_one(db, settings, message, listing, owner, numbers, position, search_id, mode)
        if kind == "l":
            return "Moved to Losing list"
        if kind == "g":
            return "Moved to Good list"
        return {"contacted": "Marked as contacted", "bought": "Marked as bought: send /paid to record the price", "": "Mark removed"}[status]
    return "Unknown button"
