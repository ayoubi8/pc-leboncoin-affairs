from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import scheduler
from app.db import Base
from app.extraction import llm
from app.intelligence import enrich, verdict
from app.models import DzPrice, Listing, Run, Search, Settings
from app.notify import deals, system, telegram
from app.scraping import leboncoin
from app.search import query_generator, runner


def _db():
    engine = create_engine("sqlite://", future=True, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _paris_str(dt_utc: datetime) -> str:
    # winter UTC+1
    return (dt_utc + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")


def _raw_ad(lid: int, dt_utc: datetime, price=220, boosted=False, subject="Lenovo ThinkPad i5 16Go"):
    stamp = _paris_str(dt_utc)
    return {
        "list_id": lid,
        "subject": subject,
        "price": [price],
        "first_publication_date": stamp,
        "index_date": stamp,
        "url": f"/ad/{lid}",
        "owner": {"user_id": f"u{lid}", "type": "private"},
        "location": {"city": "Paris"},
        "attributes": [{"key": "shippable", "value": "true"}],
        "images": [],
        "is_boosted": boosted,
    }


def test_structured_urls_and_lean_sniper_queries():
    url = leboncoin.build_url(
        "rtx 3060",
        page=1,
        category="83",
        price_min=150,
        price_max=300,
        shippable=True,
        owner_type="private",
    )
    assert "shippable=1" in url
    assert "owner_type=private" in url
    assert "category=83" in url
    assert "price=150-300" in url
    assert "sort=time" in url

    s_laptop = Search(
        name="Legion sniper",
        tier="sniper",
        brand="Lenovo",
        cpu="i5-13420h",
        ram_min=16,
        storage_min=512,
        screen_min=15.6,
        condition="good",
        shipping_available=True,
        owner_type="private",
    )
    q_laptop = query_generator.generate_queries(s_laptop)
    assert len(q_laptop) == 1
    assert q_laptop[0].text == "Lenovo i5-13420h"  # never stuffed with RAM/storage/screen/condition
    assert q_laptop[0].params["shippable"] is True
    assert q_laptop[0].params["owner_type"] == "private"

    s_gpu = Search(name="3070", kind="gpu", tier="sniper", gpu="RTX 3070", shipping_available=True, owner_type="private")
    q_gpu = query_generator.generate_queries(s_gpu)
    assert len(q_gpu) == 1
    assert q_gpu[0].text == "RTX 3070"
    assert q_gpu[0].params["category"] == "83"
    assert q_gpu[0].params["shippable"] is True
    assert q_gpu[0].params["owner_type"] == "private"


def test_timestamp_watermark_stop_ignores_boosted_and_records_fetch_metrics(monkeypatch):
    db = _db()
    db.add(Settings(id=1, dz_price_enabled=False, telegram_enabled=False))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    watermark = now - timedelta(minutes=30)
    search = Search(name="sniper", tier="sniper", interval="10m", last_seen_pub_at=watermark)
    db.add(search)
    db.commit()

    # Page 1 has 1 old boosted ad pinned at top, 1 brand-new ad, then 3 consecutive ads <= watermark.
    page1 = [
        _raw_ad(1, now - timedelta(days=5), boosted=True),
        _raw_ad(2, now - timedelta(minutes=4), boosted=False),
        _raw_ad(3, watermark - timedelta(minutes=2), boosted=False),
        _raw_ad(4, watermark - timedelta(minutes=5), boosted=False),
        _raw_ad(5, watermark - timedelta(minutes=9), boosted=False),
    ]
    fetched_pages = []

    def fake_fetch(session, text, page=1, **kw):
        fetched_pages.append((page, kw))
        return leboncoin.ScrapePage(ads=page1 if page == 1 else [_raw_ad(99, now - timedelta(hours=2))], strategy="reader")

    monkeypatch.setattr(leboncoin, "fetch_page", fake_fetch)
    monkeypatch.setattr(leboncoin, "make_session", lambda: None)
    monkeypatch.setattr(llm, "available", lambda s: False)
    monkeypatch.setattr(runner.time, "sleep", lambda *_: None)

    run = runner.run_search(db, search.id, pages=3)
    assert [p for p, _ in fetched_pages] == [1]  # stopped on page 1 via watermark!
    assert run.stop_reason == "watermark"
    assert run.pages_attempted == 1
    assert run.pages_ok == 1
    assert run.pages_blocked == 0
    assert run.fetch_strategy == "reader"

    db.refresh(search)
    # Watermark advanced to the newest non-boosted ad (~4 min ago), ignoring the 5-day-old boosted ad.
    assert search.last_seen_pub_at is not None
    assert abs((search.last_seen_pub_at - (now - timedelta(minutes=4))).total_seconds()) < 5

    new_ad = db.query(Listing).filter(Listing.list_id == "2").one()
    assert new_ad.first_seen_latency_sec is not None
    assert 180 <= new_ad.first_seen_latency_sec <= 360


def test_instant_alert_wiring_and_latency_metrics(monkeypatch):
    db = _db()
    settings = Settings(
        id=1,
        telegram_enabled=True,
        telegram_bot_token="tok",
        telegram_chat_id="1",
        llm_api_key="k",
        dz_price_enabled=True,
        notify_min_verdict="good",
    )
    search = Search(
        name="sniper rtx",
        kind="gpu",
        tier="sniper",
        gpu="RTX 3070",
        notify_telegram=True,
        interval="10m",
    )
    # Pre-seed local Price Book so Phase A instant alert fires with zero LLM calls!
    db.add(DzPrice(cache_key="gpu|rtx 3070|", query="RTX 3070", kind="gpu", low_dzd=115000, median_dzd=125000, high_dzd=135000, confidence="high", ok=True, manual=True))
    db.add_all([settings, search])
    db.commit()

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    ad = _raw_ad(501, now - timedelta(minutes=6), price=220, subject="MSI RTX 3070 8Go")
    call_order = []

    monkeypatch.setattr(
        leboncoin,
        "fetch_page",
        lambda session, text, page=1, **k: leboncoin.ScrapePage(ads=[ad] if page == 1 else [], strategy="reader"),
    )
    monkeypatch.setattr(leboncoin, "make_session", lambda: None)
    monkeypatch.setattr(deals, "_check_online", lambda l: "active")
    monkeypatch.setattr(verdict, "_ask_model", lambda *a, **k: None)
    monkeypatch.setattr(llm, "available", lambda s: False)
    monkeypatch.setattr(runner.time, "sleep", lambda *_: None)
    monkeypatch.setattr(
        enrich,
        "run_for",
        lambda *a, **k: call_order.append("enrich") or 0,
    )

    sent = []

    def fake_send(s, text, **kw):
        call_order.append("telegram_send")
        sent.append(text)
        return {"ok": True, "result": {"message_id": len(sent)}}

    monkeypatch.setattr(telegram, "send_message", fake_send)

    run = runner.run_search(db, search.id, trigger="auto")
    assert run.alerts_sent == 1
    assert len(sent) == 1
    # Instant alert fired BEFORE enrichment!
    assert call_order.index("telegram_send") < call_order.index("enrich")

    listing = db.query(Listing).filter(Listing.list_id == "501").one()
    assert listing.notified_at is not None
    assert listing.alert_latency_sec is not None
    assert listing.first_seen_latency_sec is not None
    assert listing.alert_latency_sec >= listing.first_seen_latency_sec

    metrics = system.compute_metrics(db, hours=24)
    assert metrics["fetch"]["pages_attempted"] == 2
    assert metrics["fetch"]["pages_ok"] == 2
    assert metrics["fetch"]["success_rate_pct"] == 100.0
    assert metrics["fetch"]["alerts_sent"] == 1
    assert metrics["latency"]["alert"]["samples"] == 1
    assert metrics["latency"]["alert"]["p50_sec"] is not None
    assert metrics["latency"]["discovery"]["samples"] == 1


def test_scheduler_subhour_slots_and_sniper_priority_no_digest(monkeypatch):
    t = datetime(2026, 12, 19, 14, 23, 0)
    assert scheduler.current_slot(t, "5m") == datetime(2026, 12, 19, 14, 20, 0)
    assert scheduler.next_slot(t, "5m") == datetime(2026, 12, 19, 14, 25, 0)
    assert scheduler.current_slot(t, "10m") == datetime(2026, 12, 19, 14, 20, 0)
    assert scheduler.next_slot(t, "10m") == datetime(2026, 12, 19, 14, 30, 0)
    assert scheduler.current_slot(t, "15m") == datetime(2026, 12, 19, 14, 15, 0)
    assert scheduler.next_slot(t, "15m") == datetime(2026, 12, 19, 14, 30, 0)
    assert scheduler.current_slot(t, "30m") == datetime(2026, 12, 19, 14, 0, 0)
    assert scheduler.next_slot(t, "30m") == datetime(2026, 12, 19, 14, 30, 0)

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as db:
        db.add(Settings(id=1, auto_check_enabled=True, telegram_enabled=True, telegram_bot_token="t", telegram_chat_id="1"))
        std = Search(name="standard-first-id", tier="standard", interval="1h", auto_check_enabled=True)
        snp = Search(name="sniper-second-id", tier="sniper", interval="10m", auto_check_enabled=True)
        db.add_all([std, snp])
        db.commit()

    ran = []
    digests = []
    monkeypatch.setattr(scheduler, "SessionLocal", Session)
    monkeypatch.setattr(scheduler.time, "sleep", lambda *_: None)
    monkeypatch.setattr(
        scheduler,
        "run_search",
        lambda db, sid, trigger="auto", **kw: ran.append(sid) or Run(search_id=sid, status="success", new_count=1),
    )
    monkeypatch.setattr(deals, "send_round_digest", lambda db, s, n, runs: digests.append([r.search_id for r in runs]) or True)

    scheduler.check_due_searches()
    # Sniper ran BEFORE standard even though standard has a lower ID!
    assert ran == [2, 1]
    # Digest only covers the standard search (sniper ticks never spam cycle digests).
    assert digests == [[1]]
