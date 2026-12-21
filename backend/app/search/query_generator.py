"""Build French Leboncoin search queries from a stored search profile."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..models import Search

DEFAULT_BASE = "pc portable"  # only used when the form has no inputs
CATEGORY_ID = "15"  # Leboncoin "Ordinateurs"; fixed for every search
VENDOR_TERMS = {
    "intel": "intel",
    "ryzen": "ryzen",
    "apple": "macbook",
    "snapdragon": "snapdragon",
}
CONDITION_LABELS = {
    "new": "neuf",
    "like_new": "comme neuf",
    "very_good": "très bon état",
    "good": "bon état",
    "fair": "état correct",
    "parts": "pour pièces",
}


@dataclass
class GeneratedQuery:
    text: str
    params: dict[str, Any] = field(default_factory=dict)


def _clean(value: Any) -> str:
    return str(value).strip() if value not in (None, "") else ""


def _storage_label(gb: int) -> str:
    if gb >= 1000 and gb % 1000 == 0:
        return f"{gb // 1000}to"
    return f"{gb}go"


def _spec_terms(search: Search, full: bool = True) -> list[str]:
    """Search words built only from what was entered in the form."""
    terms: list[str] = []
    if _clean(search.brand):
        terms.append(_clean(search.brand))
    if _clean(search.cpu):
        terms.append(_clean(search.cpu))
    elif _clean(search.cpu_family):
        family = _clean(search.cpu_family)
        terms.append(VENDOR_TERMS.get(family.lower(), family))
    if search.ram_min:
        terms.append(f"{int(search.ram_min)}go")
    if search.storage_min:
        terms.append(_storage_label(int(search.storage_min)))
    if full and _clean(search.gpu):
        terms.append(_clean(search.gpu))
    if full and search.screen_min:
        terms.append(f"{search.screen_min:g} pouces")
    if full and _clean(search.condition):
        terms.append(CONDITION_LABELS.get(search.condition.lower(), search.condition))
    return terms


def _apply_structured_filters(params: dict[str, Any], search: Search) -> dict[str, Any]:
    if search.price_min is not None or search.price_max is not None:
        params["price_min"] = search.price_min
        params["price_max"] = search.price_max
    if getattr(search, "shipping_available", False):
        params["shippable"] = True
    owner = _clean(getattr(search, "owner_type", "")).lower()
    if owner in ("private", "pro"):
        params["owner_type"] = owner
    return params


def _params(search: Search) -> dict[str, Any]:
    return _apply_structured_filters({"category": CATEGORY_ID}, search)


GPU_CATEGORY_ID = "83"  # Leboncoin "Accessoires informatique" (graphics cards are listed there)
PHONE_CATEGORY_ID = "17"  # Leboncoin "Téléphones & Objets connectés"
TABLET_CATEGORY_ID = "82"  # Leboncoin "Tablettes & Liseuses"


GPU_MODEL_RE = re.compile(r"\b(rtx|gtx|gt|rx|arc)\s*-?\s*(\d{3,4})\s*(ti|super|xt|xtx)?\b", re.I)


def wanted_gpu(search: Search) -> str:
    """The card the user is after: the GPU field, else a model found in the search name ("rtx 3080").

    Without this a card search with an empty GPU field returned every graphics card on Leboncoin.
    """
    explicit = _clean(search.gpu)
    if explicit:
        return explicit
    if getattr(search, "kind", "laptop") != "gpu":
        return ""
    match = GPU_MODEL_RE.search(_clean(getattr(search, "name", "")))
    if not match:
        return ""
    return " ".join(x for x in (match.group(1).upper(), match.group(2), (match.group(3) or "").upper()) if x)


def _sniper_terms(search: Search) -> list[str]:
    """Lean, broad terms for sniper mode: never stuff RAM/storage/screen/condition into text."""
    terms: list[str] = []
    if _clean(search.brand):
        terms.append(_clean(search.brand))
    if _clean(search.cpu):
        terms.append(_clean(search.cpu))
    elif _clean(search.cpu_family):
        family = _clean(search.cpu_family)
        terms.append(VENDOR_TERMS.get(family.lower(), family))
    if _clean(search.gpu):
        terms.append(_clean(search.gpu))
    if not terms and _clean(search.keyword):
        terms.append(_clean(search.keyword))
    return terms


def _gpu_queries(search: Search) -> list[GeneratedQuery]:
    """Bare graphics-card searches: model name first, then the generic French phrase."""
    model = wanted_gpu(search) or _clean(search.brand)
    params = _apply_structured_filters({"category": GPU_CATEGORY_ID}, search)
    if getattr(search, "tier", "standard") == "sniper":
        text = model or "carte graphique"
        return [GeneratedQuery(text=text, params=dict(params))]
    texts = [model] if model else []
    texts.append(f"carte graphique {model}".strip())
    seen: set[str] = set()
    out = []
    for text in texts:
        if text.lower() not in seen:
            seen.add(text.lower())
            out.append(GeneratedQuery(text=text, params=dict(params)))
    return out


def generate_queries(search: Search, limit: int = 3) -> list[GeneratedQuery]:
    """Full query first, then a lighter one without GPU/screen/condition.

    In sniper mode, emits a single lean broad query so casual sellers with short
    titles are never filtered out on Leboncoin; local match.py enforces exact specs.
    With no inputs at all the text falls back to "pc portable" so the search is not empty.
    """
    kind = (getattr(search, "kind", "laptop") or "laptop").lower()
    if kind == "gpu":
        return _gpu_queries(search)[:limit]
    if kind in ("phone", "tablet"):
        cat = _clean(search.category) or (PHONE_CATEGORY_ID if kind == "phone" else TABLET_CATEGORY_ID)
        text = _clean(search.keyword) or _clean(search.name)
        params = _apply_structured_filters({"category": cat}, search)
        return [GeneratedQuery(text=text, params=dict(params))] if text else []
    params = _params(search)
    if getattr(search, "tier", "standard") == "sniper":
        text = " ".join(" ".join(_sniper_terms(search)).split()) or DEFAULT_BASE
        return [GeneratedQuery(text=text, params=dict(params))]
    queries: list[GeneratedQuery] = []
    seen: set[str] = set()

    for full in (True, False):
        text = " ".join(" ".join(_spec_terms(search, full=full)).split()) or _clean(search.keyword) or DEFAULT_BASE
        if text.lower() not in seen:
            seen.add(text.lower())
            queries.append(GeneratedQuery(text=text, params=dict(params)))

    return queries[:limit]
