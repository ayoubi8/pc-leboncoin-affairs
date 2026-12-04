"""Your good-price range, "at your price" alerts, 15-day expiry and removal of ads gone from Leboncoin."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.intelligence import target, verdict
from app.models import Listing, Search, SearchListing, Settings, TgMessage
from app.notify import browser, cleanup, deals, telegram
from app.search import runner


def _db():
    engine = create_engine("sqlite://", future=True, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _paris(hours_ago: float) -> str:
    return (datetime.utcnow() - timedelta(hours=hours_ago) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")


def _world(db, **search_kw):
    settings = Settings(id=1, telegram_enabled=True, telegram_bot_token="t", telegram_chat_id="1", llm_api_key="k", notify_max_per_run=5)
    search = Search(name="cards", target_min_eur=200, target_max_eur=250, **search_kw)
    db.add_all([settings, search])
    db.commit()
    return settings, search


def _ad(db, search, subject, price, hours=2.0, **kw):
    listing = Listing(subject=subject, price_eur=price, url=f"https://lbc/{subject}", first_publication_date=_paris(hours),
                      specs={"cpu": "i5-13420h"}, images=[], ship_ok="yes", list_id=kw.pop("list_id", subject), **kw)
    db.add(listing)
    db.commit()
    db.add(SearchListing(search_id=search.id, listing_id=listing.id))
    db.commit()
    return listing


class Phone:
    def __init__(self, monkeypatch):
        self.sent, self.retired = [], []
        monkeypatch.setattr(telegram, "send_message", self.send)
        monkeypatch.setattr(telegram, "retire_message", lambda s, mid, photo, age, note: self.retired.append((mid, round(age), note)) or ("deleted" if age < 47 else "edited"))
        monkeypatch.setattr(deals, "_check_online", lambda l: "active")
        monkeypatch.setattr(verdict, "_ask_model", lambda *a, **k: None)

    def send(self, settings, text, photo_url=None, buttons=None, reply_to=None):
        self.sent.append({"text": text, "buttons": buttons or []})
        return {"ok": True, "result": {"message_id": 100 + len(self.sent)}}


def test_rating_against_your_range_with_15_percent_negotiation():
    search = Search(target_min_eur=200, target_max_eur=250)
    rate = lambda price: target.rate(search, Listing(price_eur=price))
    assert rate(260)["status"] == "in" and rate(260)["expected_eur"] == 221
    assert rate(300)["status"] == "near" and rate(300)["expected_eur"] == 255  # <= 287.5
    assert rate(340)["status"] == "above"
    low = rate(200)
    assert low["status"] == "in" and low["below_range"] and "below your 200–250 €" in target.describe(low)
    assert "5 € above your 200–250 €" in target.describe(rate(300))
    assert target.rate(Search(), Listing(price_eur=100)) is None  # no range set
    custom = Search(target_max_eur=250, nego_discount_pct=0, near_margin_pct=0)
    assert target.rate(custom, Listing(price_eur=260))["status"] == "above"


def test_at_your_price_alerts_go_out_once_cheapest_first(monkeypatch):
    db = _db()
    settings, search = _world(db)
    near = _ad(db, search, "Near card", 300)
    cheap = _ad(db, search, "Cheap card", 240)
    _ad(db, search, "Dear card", 400)
    _ad(db, search, "Old card", 240, hours=24 * 16)
    phone = Phone(monkeypatch)

    stats = deals.notify_targets(db, settings, search)
    assert stats["sent"] == 2
    alerts = [m for m in phone.sent if "YOUR PRICE" in m["text"]]
    assert len(phone.sent) == 2  # negotiation message is on-demand only
    assert "AT YOUR PRICE" in alerts[0]["text"] and "Cheap card" in alerts[0]["text"]
    assert "NEAR YOUR PRICE" in alerts[1]["text"] and "Near card" in alerts[1]["text"]
    assert "Expected after −15% negotiation: 204 €" in alerts[0]["text"]
    assert db.query(TgMessage).count() == 2 and cheap.target_alerted_at and near.tg_seen_at
    deals.send_negotiation_message(db, settings, near, search=search, reply_to=102)
    assert "250" in phone.sent[-1]["text"]  # offer at the top of your range when requested

    phone.sent.clear()
    assert deals.notify_targets(db, settings, search)["sent"] == 0  # never twice
    near.price_eur = 270  # dropped by more than 5 %
    db.commit()
    assert deals.notify_targets(db, settings, search)["sent"] == 1 and "PRICE DROP" in phone.sent[0]["text"]


def test_the_bot_opens_a_search_on_the_best_priced_new_offer(monkeypatch):
    db = _db()
    settings, search = _world(db)
    near = _ad(db, search, "Near card", 300)
    cheap = _ad(db, search, "Cheap card", 240)
    profit = _ad(db, search, "Profitable dear card", 400, dz_price_median_dzd=300_000, dz_confidence="high")
    rows, counts = browser.queue(db, settings, search.id, "g")
    assert [r[0].subject for r in rows] == ["Cheap card", "Near card", "Profitable dear card"]
    assert counts["target"] == 2 and counts["new_target"] == 2
    cheap.tg_seen_at = datetime.utcnow() - timedelta(days=1)  # seen yesterday: goes after the new ones
    db.commit()
    rows, _ = browser.queue(db, settings, search.id, "g")
    assert [r[0].subject for r in rows] == ["Near card", "Profitable dear card", "Cheap card"]
    text, _ = browser.menu(db, settings)
    assert "2 at your price (1 new)" in text
    assert "🤝 Expected after −15% negotiation" in browser.card(settings, near, search, None, "1/3")


def test_ads_older_than_15_days_are_deleted_with_their_messages(monkeypatch):
    db = _db()
    settings, search = _world(db)
    old = _ad(db, search, "Old ad", 240, hours=24 * 16)
    kept = _ad(db, search, "Old ad I contacted", 240, hours=24 * 16, pipeline_status="contacted")
    fresh = _ad(db, search, "Fresh ad", 240)
    now = datetime.utcnow()
    db.add_all([TgMessage(listing_id=old.id, message_id=1, sent_at=now - timedelta(hours=3)),
                TgMessage(listing_id=old.id, message_id=2, sent_at=now - timedelta(days=5)),
                TgMessage(listing_id=kept.id, message_id=3, sent_at=now - timedelta(days=5))])
    db.commit()
    phone = Phone(monkeypatch)

    stats = cleanup.clean(db, settings, force=True)
    assert stats["expired"] == 1 and stats["kept"] == 1
    assert db.get(Listing, old.id) is None and db.get(Listing, kept.id) is not None and db.get(Listing, fresh.id) is not None
    assert db.query(SearchListing).count() == 2 and db.query(TgMessage).count() == 0
    assert {(m, a) for m, a, _ in phone.retired} == {(1, 3), (2, 120), (3, 120)}
    assert all("Expired" in note for _, _, note in phone.retired)


def test_ads_gone_from_leboncoin_are_found_and_removed(monkeypatch):
    from app.scraping import leboncoin

    db = _db()
    settings, search = _world(db)
    gone = _ad(db, search, "Sold card", 240, missing_scans=2)
    contacted = _ad(db, search, "Card I contacted", 240, pipeline_status="contacted")
    alive = _ad(db, search, "Live card", 240)
    alive.last_checked_at = datetime.utcnow()  # checked recently: not due
    db.add(TgMessage(listing_id=gone.id, message_id=7, sent_at=datetime.utcnow() - timedelta(days=3)))
    db.commit()
    phone = Phone(monkeypatch)
    pages = {gone.url: "gone", contacted.url: "gone"}
    checked = []
    monkeypatch.setattr(leboncoin, "check_ad_status", lambda session, url: checked.append(url) or pages.get(url, "active"))

    stats = cleanup.recheck(db, settings, limit=5)
    assert checked[0] == gone.url and alive.url not in checked  # the ad missing from two scans goes first
    assert stats["gone"] == 2
    assert db.get(Listing, gone.id) is None and db.get(Listing, contacted.id) is not None  # your contacted deal stays
    assert phone.retired == [(7, 72, cleanup.GONE_NOTE)]
    assert phone.sent == []  # gone-ad cleanup never sends extra Telegram notifications


def test_scans_count_ads_missing_from_their_window_and_skip_expired_ones():
    db = _db()
    settings, search = _world(db)
    missing = _ad(db, search, "Vanished", 240, hours=2, list_id="1")
    present = _ad(db, search, "Still listed", 240, hours=3, list_id="2")
    older = _ad(db, search, "Older than the window", 240, hours=50, list_id="3")
    results = [{"list_id": "2", "first_publication_date": _paris(3)}, {"list_id": "4", "first_publication_date": _paris(10)}]
    runner.count_missing(db, search, results)
    runner.count_missing(db, search, results)
    assert missing.missing_scans == 2 and present.missing_scans == 0 and not older.missing_scans
    ads = [{"first_publication_date": _paris(24 * 16)}, {"first_publication_date": _paris(5)}, {"first_publication_date": ""}]
    assert len(runner.drop_expired(ads)) == 2
