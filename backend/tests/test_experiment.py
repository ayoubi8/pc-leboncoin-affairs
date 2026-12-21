"""Tests for the 7-day Dealsfinder profitability experiment:
- price_interval.py (filters, IQR outliers, percentiles, confidence, TTL cache)
- analyze_day.py (exact profit math, robust keep/drop rules, longevity, baseline separation)
- run_daily.py (idempotency, proposal gating, 5-line summary)
- FastAPI experiment & price-book upsert endpoints
"""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKSPACE_ROOT = REPO_ROOT.parent
SCRIPTS_DIR = WORKSPACE_ROOT / ".agents" / "skills" / "dealsfinder-experiment" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import analyze_day  # noqa: E402
import price_interval  # noqa: E402
import run_daily  # noqa: E402
from app.main import app  # noqa: E402
from app.db import init_db  # noqa: E402


# ------------------------------------------------------------ price_interval
def test_price_interval_filters_placeholders_defects_variants_and_outliers():
    payload = {
        "model_key": "rtx 3080 10gb",
        "kind": "gpu",
        "required_tokens": ["3080", "10gb"],
        "forbidden_tokens": ["12gb", "ti"],
        "asof_date": "2026-12-21",
        "listings": [
            {"title": "RTX 3080 10GB Asus", "price_dzd": 120000, "url": "https://ouedkniss.com/1"},
            {"title": "RTX 3080 10GB MSI", "price_dzd": 125000, "url": "https://ouedkniss.com/2"},
            {"title": "RTX 3080 10GB EVGA", "price_dzd": 122000, "url": "https://ouedkniss.com/3"},
            {"title": "RTX 3080 10GB Gigabyte", "price_dzd": 128000, "url": "https://ouedkniss.com/4"},
            {"title": "RTX 3080 10GB Zotac", "price_dzd": 124000, "url": "https://ouedkniss.com/5"},
            # Exclusions:
            {"title": "RTX 3080 10GB 1 DA إتصال", "price_dzd": 1, "url": "https://ouedkniss.com/bad1"},
            {"title": "RTX 3080 10GB appel", "price_dzd": 3500, "url": "https://ouedkniss.com/bad2"},
            {"title": "RTX 3080 10GB pour pièces HS", "price_dzd": 90000, "url": "https://ouedkniss.com/bad3"},
            {"title": "RTX 3080 10GB waterblock seul", "price_dzd": 15000, "url": "https://ouedkniss.com/bad4"},
            {"title": "RTX 3080 12GB OC", "price_dzd": 145000, "url": "https://ouedkniss.com/bad5"},
            {"title": "RTX 3080 Ti 10GB", "price_dzd": 160000, "url": "https://ouedkniss.com/bad6"},
            # Duplicate URL:
            {"title": "RTX 3080 10GB Asus", "price_dzd": 120000, "url": "https://ouedkniss.com/1"},
            # Extreme outlier:
            {"title": "RTX 3080 10GB Collector", "price_dzd": 500000, "url": "https://ouedkniss.com/bad7"},
        ],
    }
    res = price_interval.compute_interval(payload)
    assert res["n"] == 5
    assert res["confidence"] == "medium"
    assert res["eligible"] is True
    assert res["median_dzd"] == 124000.0
    assert res["p25_dzd"] == 122000.0
    assert res["p75_dzd"] == 125000.0
    assert res["source"] == "gemini_search"
    assert res["label"] == "estimate"
    assert res["excluded_count"] == 8
    # floor((124000 / 280) / 1.15 - 55) = floor(385.09 - 55) = 330
    assert res["recommended_price_max_eur"] == 330.0


def test_price_interval_confidence_and_mdm_filter():
    raw = {
        "model_key": "macbook pro m1",
        "kind": "laptop",
        "listings": [
            {"title": f"MacBook Pro M1 #{i}", "price_dzd": 180000 + i * 1000, "url": f"https://ok.dz/{i}"}
            for i in range(4)
        ] + [
            {"title": "MacBook Pro M1 MDM locked", "price_dzd": 110000, "url": "https://ok.dz/mdm"},
            {"title": "MacBook Pro M1 iCloud bloqué", "price_dzd": 100000, "url": "https://ok.dz/icloud"},
        ],
    }
    res = price_interval.compute_interval(raw)
    assert res["n"] == 4
    assert res["confidence"] == "low"
    assert res["eligible"] is False
    assert res["status"] == "insufficient_data"

    raw_high = {
        "model_key": "thinkpad t14",
        "kind": "laptop",
        "listings": [
            {"title": f"ThinkPad T14 #{i}", "price_dzd": 95000 + i * 500, "url": f"https://ok.dz/t{i}"}
            for i in range(10)
        ],
    }
    res_high = price_interval.compute_interval(raw_high)
    assert res_high["n"] == 10
    assert res_high["confidence"] == "high"
    assert res_high["eligible"] is True


def test_price_interval_7day_cache_ttl(tmp_path: Path):
    cache = {
        "rtx 3080 10gb": {"model_key": "rtx 3080 10gb", "asof_date": "2026-12-15", "n": 7, "median_dzd": 124000}
    }
    price_interval.save_cache(tmp_path, cache)
    # 6 days old -> cache hit
    assert price_interval.check_cache(tmp_path, "rtx 3080 10gb", today=date(2026, 12, 21)) is not None
    # 7 days old -> cache expired
    assert price_interval.check_cache(tmp_path, "rtx 3080 10gb", today=date(2026, 12, 22)) is None


# --------------------------------------------------------------- analyze_day
def test_profit_formula_boundaries_and_conservative_margin():
    # total_cost = 345 + 55 = 400 EUR. At 15% exactly: revenue = 460 EUR -> 460 * 280 = 128800 DZD
    exact = analyze_day.compute_profit_metrics(345.0, 128800.0)
    assert exact["total_cost_eur"] == 400.0
    assert exact["margin_pct"] == 15.0
    assert exact["profitable"] is True
    assert exact["conservative_margin_pct"] < 15.0
    assert exact["robust"] is False

    just_below = analyze_day.compute_profit_metrics(345.0, 128788.0)  # 14.99%
    assert just_below["margin_pct"] < 15.0
    assert just_below["profitable"] is False
    assert just_below["robust"] is False

    # High margin where even 0.9 * revenue >= 1.15 * total_cost
    # Need revenue >= 400 * 1.15 / 0.9 = 511.12 EUR -> 143200 DZD
    robust = analyze_day.compute_profit_metrics(345.0, 145000.0)
    assert robust["profitable"] is True
    assert robust["robust"] is True


def test_keep_at_3_robust_deals_drop_at_3_days_and_baseline_separation():
    state = analyze_day.init_empty_state()
    state["categories"] = [
        {
            "id": "cat-win",
            "name": "Winner Model",
            "group": "experiment",
            "status": "active",
            "kind": "laptop",
            "search_id": 101,
            "model_key": "winner",
            "days_checked": 0,
            "profitable_count": 0,
            "robust_count": 0,
            "missing_price_count": 0,
            "avg_longevity_hours": None,
            "required_tokens": [],
            "forbidden_tokens": [],
        },
        {
            "id": "cat-lose",
            "name": "Loser Model",
            "group": "experiment",
            "status": "active",
            "kind": "gpu",
            "search_id": 102,
            "model_key": "loser",
            "days_checked": 0,
            "profitable_count": 0,
            "robust_count": 0,
            "missing_price_count": 0,
            "avg_longevity_hours": None,
            "required_tokens": [],
            "forbidden_tokens": [],
        },
        {
            "id": "baseline-8",
            "name": "Baseline Laptop",
            "group": "baseline",
            "status": "baseline",
            "kind": "laptop",
            "search_id": 8,
            "model_key": "baseline-8",
            "days_checked": 0,
            "profitable_count": 0,
            "robust_count": 0,
            "missing_price_count": 0,
            "avg_longevity_hours": None,
            "required_tokens": [],
            "forbidden_tokens": [],
        },
    ]
    pb = [
        {"key": "winner", "ok": True, "median_dzd": 168000, "low_dzd": 160000, "high_dzd": 175000, "confidence": "high", "source": "gemini_search"},
        {"key": "loser", "ok": True, "median_dzd": 70000, "low_dzd": 65000, "high_dzd": 75000, "confidence": "medium", "source": "gemini_search"},
    ]
    now = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
    results = {
        101: [
            {"id": 1, "subject": "Winner A", "price_eur": 300, "profit_ask_eur": -999, "first_publication_date": (now - timedelta(hours=10)).isoformat()},
            {"id": 2, "subject": "Winner B", "price_eur": 310, "first_publication_date": (now - timedelta(hours=20)).isoformat()},
            {"id": 3, "subject": "Winner C", "price_eur": 320, "first_publication_date": (now - timedelta(hours=30)).isoformat()},
            {"id": 4, "subject": "Winner D pour pièces", "price_eur": 100},  # defect excluded
        ],
        102: [
            {"id": 10, "subject": "Loser A", "price_eur": 300},  # negative margin
        ],
        8: [
            {"id": 20, "subject": "Baseline No Price", "price_eur": 400},  # missing DZ price
        ],
    }
    disabled: list[int] = []

    # Day 1: winner hits 3 robust -> kept; baseline stays baseline with missing DZ counted
    day1 = analyze_day.evaluate_day(state, [], results, pb, "2026-12-21", now_dt=now, disable_fn=disabled.append)
    assert day1["kept_today"] == ["cat-win"]
    assert day1["missing_price_count"] == 1
    assert day1["robust_count"] == 3
    assert state["categories"][0]["status"] == "kept"
    assert state["categories"][0]["avg_longevity_hours"] == 20.0
    assert state["categories"][1]["status"] == "active"
    assert state["categories"][2]["status"] == "baseline"
    assert disabled == []

    # Day 2: loser still active (only 2 days checked)
    analyze_day.evaluate_day(state, [], results, pb, "2026-12-22", now_dt=now + timedelta(days=1), disable_fn=disabled.append)
    assert state["categories"][1]["status"] == "active"
    assert disabled == []

    # Day 3: loser hits 3 days with 0 profitable -> dropped + search disabled; baseline untouched
    day3 = analyze_day.evaluate_day(state, [], results, pb, "2026-12-23", now_dt=now + timedelta(days=2), disable_fn=disabled.append)
    assert len(day3["dropped_today"]) == 1
    assert day3["dropped_today"][0]["id"] == "cat-lose"
    assert "negative_margin" in day3["dropped_today"][0]["reason"]
    assert disabled == [102]
    assert state["categories"][2]["status"] == "baseline"
    assert len(state["seen_profitable_listing_ids"]) == 3  # deduplicated across 3 days


def test_legacy_openrouter_prices_are_ignored():
    state = analyze_day.init_empty_state()
    state["categories"] = [
        {
            "id": "cat-gpu",
            "name": "Generic GPU",
            "group": "experiment",
            "status": "active",
            "kind": "gpu",
            "search_id": 6,
            "model_key": "generic gpu",
            "days_checked": 0,
            "profitable_count": 0,
            "robust_count": 0,
            "missing_price_count": 0,
            "avg_longevity_hours": None,
            "required_tokens": [],
            "forbidden_tokens": [],
        }
    ]
    # Legacy non-gemini, non-manual PriceBook row must be ignored
    pb = [{"key": "generic gpu", "ok": True, "median_dzd": 340000, "source": "", "manual": False}]
    # Legacy listing dz_price_median_dzd must also be ignored
    results = {6: [{"id": 251, "subject": "MSI RTX 3070 Ti", "price_eur": 435.0, "dz_price_median_dzd": 340000.0}]}
    day = analyze_day.evaluate_day(state, [{"id": 1, "name": "Old"}], results, pb, "2026-12-21", include_baseline=False)
    assert day["deals"] == []
    assert day["missing_price_count"] == 1
    assert len(state["categories"]) == 1  # baseline NOT seeded when include_baseline=False


def test_run_daily_idempotency_and_missing_proposals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    class FakeClient:
        def __init__(self, base_url=None): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def list_searches(self): return []
        def list_price_book(self): return []
        def get_search_results(self, sid, **kw): return {"items": []}
        def disable_search(self, sid): return {}
        def create_search(self, payload): return {"id": 99}
        def send_telegram_summary(self, lines): return {"ok": False, "error": "test"}

    monkeypatch.setattr(run_daily, "DealsfinderClient", FakeClient)

    out1 = run_daily.run(tmp_path, today_str="2026-12-21", no_telegram=True)
    assert out1["skipped"] is False
    assert out1["day"] == 1
    assert len(out1["lines"]) == 5

    # Same day -> idempotent skip
    out2 = run_daily.run(tmp_path, today_str="2026-12-21", no_telegram=True)
    assert out2["skipped"] is True
    assert out2["reason"] == "already_ran_today"

    state = json.loads((tmp_path / "deals_state.json").read_text(encoding="utf-8"))
    assert any(d["action"] == "skip_proposals" for d in state["decision_log"])


# --------------------------------------------------------------- FastAPI API
def test_experiment_and_pricebook_upsert_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    init_db()
    monkeypatch.setenv("EXPERIMENT_DIR", str(tmp_path))
    client = TestClient(app)

    # Empty state before first run
    r = client.get("/api/experiment/state")
    assert r.status_code == 200
    assert r.json()["status"] == "not_started"

    # Writes state with secret key -> must be sanitized
    (tmp_path / "deals_state.json").write_text(
        json.dumps({"status": "running", "current_day": 1, "telegram_bot_token": "SECRET123"}),
        encoding="utf-8",
    )
    r2 = client.get("/api/experiment/state")
    assert r2.status_code == 200
    body = r2.json()
    assert body["current_day"] == 1
    assert "telegram_bot_token" not in body

    # Missing run -> 404; present run -> 200
    assert client.get("/api/experiment/runs/1").status_code == 404
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir(parents=True)
    (runs_dir / "day_1.json").write_text(json.dumps({"day": 1, "deals": []}), encoding="utf-8")
    assert client.get("/api/experiment/runs/1").status_code == 200

    # PriceBook upsert round-trip
    test_key = "pytest-exp-rtx3080-10gb"
    up = client.post(
        "/api/price-book/upsert",
        json={
            "cache_key": test_key,
            "query": "RTX 3080 10GB",
            "kind": "gpu",
            "low_dzd": 120000,
            "median_dzd": 124000,
            "high_dzd": 130000,
            "confidence": "medium",
            "sources": ["https://ouedkniss.com/test"],
            "source": "gemini_search",
            "sample_count": 7,
            "asof_date": "2026-12-21",
            "label": "estimate",
        },
    )
    assert up.status_code == 200
    row = up.json()
    assert row["source"] == "gemini_search"
    assert row["sample_count"] == 7
    assert row["label"] == "estimate"
    assert row["median_dzd"] == 124000
    # Cleanup synthetic row
    client.delete(f"/api/price-book/{row['id']}")
