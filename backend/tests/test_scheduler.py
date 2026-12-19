from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import scheduler
from app.db import Base
from app.models import Search, Settings


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _setup(monkeypatch, searches, auto=True):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as db:
        db.add(Settings(id=1, auto_check_enabled=auto))
        db.add_all(searches)
        db.commit()
    ran = []
    monkeypatch.setattr(scheduler, "SessionLocal", Session)
    monkeypatch.setattr(scheduler, "run_search", lambda db, sid, trigger="manual", **kw: ran.append((sid, trigger)))
    return ran


def _search(name, interval, slot=None, enabled=True, **kw):
    return Search(name=name, interval=interval, auto_check_enabled=enabled, last_cycle_slot=slot, **kw)


def test_clock_aligned_slots_for_all_intervals():
    t = datetime(2026, 12, 6, 13, 40, 0)
    assert scheduler.current_slot(t, "1h") == datetime(2026, 12, 6, 13, 0)
    assert scheduler.next_slot(t, "1h") == datetime(2026, 12, 6, 14, 0)
    assert scheduler.current_slot(t, "2h") == datetime(2026, 12, 6, 12, 0)
    assert scheduler.next_slot(t, "2h") == datetime(2026, 12, 6, 14, 0)
    assert scheduler.current_slot(t, "4h") == datetime(2026, 12, 6, 12, 0)
    assert scheduler.next_slot(t, "4h") == datetime(2026, 12, 6, 16, 0)
    assert scheduler.current_slot(t, "6h") == datetime(2026, 12, 6, 12, 0)
    assert scheduler.next_slot(t, "6h") == datetime(2026, 12, 6, 18, 0)
    assert scheduler.current_slot(t, "12h") == datetime(2026, 12, 6, 12, 0)
    assert scheduler.next_slot(t, "12h") == datetime(2026, 12, 7, 0, 0)
    assert scheduler.current_slot(t, "daily") == datetime(2026, 12, 6, 7, 0)
    assert scheduler.next_slot(t, "daily") == datetime(2026, 12, 7, 7, 0)
    early = datetime(2026, 12, 6, 6, 30)
    assert scheduler.current_slot(early, "daily") == datetime(2026, 12, 5, 7, 0)
    assert scheduler.next_slot(early, "daily") == datetime(2026, 12, 6, 7, 0)


def test_due_searches_run_and_others_wait(monkeypatch):
    now = _now()
    ran = _setup(monkeypatch, [
        _search("never-run", "1h", None),                                                  # id 1: never ran -> run
        _search("1h-old", "1h", scheduler.current_slot(now, "1h") - timedelta(hours=1)),   # id 2: previous slot -> run
        _search("1h-done", "1h", scheduler.current_slot(now, "1h")),                       # id 3: already ran this slot -> wait
        _search("2h-old", "2h", scheduler.current_slot(now, "2h") - timedelta(hours=2)),   # id 4: due
        _search("4h-done", "4h", scheduler.current_slot(now, "4h")),                       # id 5: wait
        _search("6h-old", "6h", scheduler.current_slot(now, "6h") - timedelta(hours=6)),   # id 6: due
        _search("12h-done", "12h", scheduler.current_slot(now, "12h")),                    # id 7: wait
        _search("daily-old", "daily", scheduler.current_slot(now, "daily") - timedelta(days=1)),  # id 8: due
        _search("daily-done", "daily", scheduler.current_slot(now, "daily")),              # id 9: wait
        _search("disabled", "1h", None, enabled=False),                                    # id 10: never
    ])
    monkeypatch.setattr(scheduler.time, "sleep", lambda *_: None)
    scheduler.check_due_searches()
    assert sorted(sid for sid, _ in ran) == [1, 2, 4, 6, 8]
    assert all(trigger == "auto" for _, trigger in ran)


def test_global_switch_off_runs_nothing(monkeypatch):
    ran = _setup(monkeypatch, [_search("a", "1h", None)], auto=False)
    scheduler.check_due_searches()
    assert ran == []


def test_new_search_created_5_min_before_next_cycle_aligns_with_group(monkeypatch):
    """A new 1h search created at 13:55 shares the 14:00 slot with existing 1h searches."""
    created_at = datetime(2026, 12, 6, 13, 55, 0)
    next_cycle = datetime(2026, 12, 6, 14, 0, 10)
    slot_13 = scheduler.current_slot(created_at, "1h")

    existing = _search("old-1h", "1h", slot=slot_13, last_run_at=datetime(2026, 12, 6, 13, 0, 5), last_run_status="success")
    brand_new = _search("new-1h", "1h", slot=slot_13, last_run_at=created_at, last_run_status="success")

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as db:
        db.add_all([existing, brand_new])
        db.commit()
        assert not scheduler.is_due(db, existing, created_at)
        assert not scheduler.is_due(db, brand_new, created_at)
        # 5 minutes later, at 14:00, BOTH are due together!
        assert scheduler.is_due(db, existing, next_cycle)
        assert scheduler.is_due(db, brand_new, next_cycle)


def test_failed_6h_search_retries_after_1h_then_resumes_cycle():
    t12 = datetime(2026, 12, 6, 12, 0, 0)
    s6 = _search("gpu-6h", "6h", slot=t12, last_run_at=t12, last_run_status="blocked")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as db:
        db.add(s6)
        db.commit()
        # 30 minutes later: not yet
        assert not scheduler.is_due(db, s6, t12 + timedelta(minutes=30))
        # 1 hour later: retry is due even though next 6h slot is 18:00
        assert scheduler.is_due(db, s6, t12 + timedelta(hours=1))
        # Once retry succeeds, it waits for the aligned 18:00 slot
        s6.last_run_status = "success"
        s6.last_run_at = t12 + timedelta(hours=1)
        db.commit()
        assert not scheduler.is_due(db, s6, t12 + timedelta(hours=2))
        assert scheduler.is_due(db, s6, datetime(2026, 12, 6, 18, 0, 5))


def test_auto_cycle_sends_one_digest_and_no_per_ad_spam(monkeypatch):
    from app.models import Run
    from app.notify import telegram
    from app.scraping import leboncoin
    from app.search import runner

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as db:
        db.add(Settings(id=1, auto_check_enabled=True, telegram_enabled=True, telegram_bot_token="t", telegram_chat_id="1", dz_price_enabled=False))
        s1 = Search(name="rtx 3070", gpu="rtx 3070", interval="1h", auto_check_enabled=True)
        s2 = Search(name="thinkpad", cpu="i5", interval="1h", auto_check_enabled=True)
        db.add_all([s1, s2])
        db.commit()
        db.add(Run(search_id=s1.id, status="success", started_at=_now(), finished_at=_now()))
        db.commit()

    monkeypatch.setattr(scheduler, "SessionLocal", Session)
    monkeypatch.setattr(scheduler.time, "sleep", lambda *_: None)
    monkeypatch.setattr(runner.time, "sleep", lambda *_: None)
    monkeypatch.setattr(leboncoin, "make_session", lambda: None)

    now_str = _now().strftime("%Y-%m-%d %H:%M:%S")
    def fake_fetch(session, text, page=1, **kw):
        if "3070" in text and page == 1:
            return leboncoin.ScrapePage(ads=[{
                "list_id": 101, "subject": "MSI RTX 3070", "price": [210],
                "first_publication_date": now_str, "index_date": now_str,
                "url": "/ad/101", "owner": {"user_id": "u1"}, "location": {"city": "Lyon"},
                "attributes": [], "images": {},
            }])
        return leboncoin.ScrapePage(ads=[])

    monkeypatch.setattr(leboncoin, "fetch_page", fake_fetch)
    sent = []
    monkeypatch.setattr(telegram, "send_message", lambda s, text, **kw: sent.append(text) or {"ok": True, "result": {"message_id": len(sent)}})

    scheduler.check_due_searches()
    assert len(sent) == 1
    assert "RTX 3070" in sent[0] and "thinkpad" not in sent[0]
