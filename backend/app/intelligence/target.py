"""Your own good-price range per search.

An ad's expected price is its asking price minus the discount negotiation usually gets (15 % by default):
  - "in"   expected price at or below the top of your range (below the range is a better price, still "in")
  - "near" expected price up to ``near_margin_pct`` (15 %) above the top of the range
  - "above" anything dearer
Plain maths: no Algerian price and no AI needed.
"""

from __future__ import annotations

from typing import Any, Optional

from ..models import Listing, Search

DEFAULT_DISCOUNT_PCT = 15.0
DEFAULT_NEAR_PCT = 15.0
LABELS = {"in": "🎯 AT YOUR PRICE", "near": "🟢 NEAR YOUR PRICE"}


def has_target(search: Optional[Search]) -> bool:
    return bool(search is not None and search.target_max_eur)


def _pct(value: Optional[float], default: float) -> float:
    return max(0.0, min(60.0, float(default if value is None else value)))


def rate(search: Optional[Search], listing: Listing) -> Optional[dict[str, Any]]:
    """None when the search has no target or the ad has no price."""
    if not has_target(search) or not listing.price_eur:
        return None
    discount = _pct(search.nego_discount_pct, DEFAULT_DISCOUNT_PCT)
    margin = _pct(search.near_margin_pct, DEFAULT_NEAR_PCT)
    top = float(search.target_max_eur)
    low = float(search.target_min_eur) if search.target_min_eur and search.target_min_eur < top else None
    expected = round(listing.price_eur * (1 - discount / 100), 2)
    near_top = round(top * (1 + margin / 100), 2)
    status = "in" if expected <= top else "near" if expected <= near_top else "above"
    return {
        "status": status,
        "expected_eur": expected,
        "discount_pct": discount,
        "target_min_eur": low,
        "target_max_eur": top,
        "near_max_eur": near_top,
        "over_eur": round(expected - top, 2),  # negative: below the top of your range
        "below_range": low is not None and expected < low,
    }


def good(rating: Optional[dict[str, Any]]) -> bool:
    return bool(rating and rating["status"] in ("in", "near"))


def describe(rating: dict[str, Any]) -> str:
    """'Expected after negotiation 255 € · 5 € above your 200–250 €'."""
    span = f"{rating['target_min_eur']:.0f}–{rating['target_max_eur']:.0f} €" if rating["target_min_eur"] else f"{rating['target_max_eur']:.0f} €"
    over = rating["over_eur"]
    if over > 0:
        where = f"{over:.0f} € above your {span}"
    elif rating["below_range"]:
        where = f"below your {span}"
    else:
        where = f"inside your {span}"
    return f"Expected after −{rating['discount_pct']:.0f}% negotiation: {rating['expected_eur']:.0f} € · {where}"


def offer_eur(search: Search, listing: Listing) -> float:
    """The opening offer for a target alert: the top of your range, never above the asking price, rounded to 5 €."""
    top = float(search.target_max_eur or listing.price_eur or 0)
    floor = (listing.price_eur or top) * 0.7  # an offer far below the ask just gets ignored
    return float(min(listing.price_eur or top, max(round(top / 5) * 5, round(floor / 5) * 5)))
