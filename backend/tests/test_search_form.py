from app.extraction import cpu_db, specs as specs_mod
from app.models import Search
from app.scheduler import INTERVAL_HOURS
from app.search.query_generator import generate_queries


def test_queries_come_only_from_inputs_and_fix_category():
    s = Search(name="x", keyword="gaming beast", location="Paris", category="", brand="Lenovo", cpu_family="intel", ram_min=16, condition="good")
    texts = [q.text for q in generate_queries(s)]
    assert texts == ["Lenovo intel 16go bon état", "Lenovo intel 16go"]
    assert generate_queries(s)[0].params == {"category": "15"}


def test_empty_form_falls_back_to_pc_portable():
    assert [q.text for q in generate_queries(Search(name="x"))] == ["pc portable"]


def test_vendor_terms_and_matching():
    for value, term in {"intel": "intel", "ryzen": "ryzen", "snapdragon": "snapdragon"}.items():
        assert generate_queries(Search(name="x", cpu_family=value))[0].text == term
    assert cpu_db.vendor_of("i7") == "intel"
    assert cpu_db.vendor_of("ryzen5") == "ryzen"
    assert cpu_db.vendor_of("apple_m") == "apple"
    assert cpu_db.vendor_of("snapdragon") == "snapdragon"


def test_snapdragon_extraction():
    sp, _, _ = specs_mod.extract_specs("Surface Laptop Snapdragon X Elite 16Go 512Go", "")
    assert cpu_db.family_of(sp["cpu"]) == "snapdragon"


def test_intervals():
    assert [INTERVAL_HOURS[k] for k in ("1h", "2h", "4h", "6h", "12h", "daily")] == [1, 2, 4, 6, 12, 24]


def test_duplicate_active_search_blocked_and_unique_triggers_initial_run(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.api import searches as searches_api
    from app.db import Base, get_db

    engine = create_engine("sqlite://", future=True, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()

    spawned = []
    monkeypatch.setattr(searches_api, "_spawn_initial_run", lambda _db, sid: spawned.append(sid) or True)

    app = FastAPI()
    app.include_router(searches_api.router)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)

    # First search succeeds, sets last_cycle_slot, and triggers initial scan
    r1 = client.post("/api/searches", json={"name": "i5 13420h", "cpu": "i5 13420h", "interval": "1h", "auto_check_enabled": True})
    assert r1.status_code == 201
    created = r1.json()
    assert created["last_cycle_slot"] is not None
    assert spawned == [created["id"]]

    # Equivalent active search (different punctuation/case) is blocked with 409
    r2 = client.post("/api/searches", json={"name": "PC i5-13420H", "cpu": "I5-13420H", "interval": "2h", "auto_check_enabled": True})
    assert r2.status_code == 409
    assert "Duplicate search" in r2.json()["detail"]

    # Sniper 15m interval is accepted; unsupported interval is rejected by schema
    r_sniper = client.post("/api/searches", json={"name": "sniper", "cpu": "i7-12700h", "tier": "sniper", "interval": "15m", "auto_check_enabled": False})
    assert r_sniper.status_code == 201
    assert r_sniper.json()["tier"] == "sniper"
    assert r_sniper.json()["interval"] == "15m"
    client.delete(f"/api/searches/{r_sniper.json()['id']}")

    r3 = client.post("/api/searches", json={"name": "other", "cpu": "i7-12700h", "interval": "3m", "auto_check_enabled": True})
    assert r3.status_code == 422

    # Different CPU succeeds on 4h cycle
    r4 = client.post("/api/searches", json={"name": "i7", "cpu": "i7-12700h", "interval": "4h", "auto_check_enabled": True})
    assert r4.status_code == 201
    assert len(spawned) == 3  # r1, r_sniper (initial run), r4


def test_fetch_page_handles_reader_429_and_preserves_reader_error(monkeypatch):
    from types import SimpleNamespace
    from app.scraping import leboncoin

    monkeypatch.setattr(leboncoin.time, "sleep", lambda *_: None)
    monkeypatch.setattr(leboncoin, "SCRAPE_STRATEGIES", ["reader", "direct"])

    direct_calls = []
    monkeypatch.setattr(leboncoin, "_fetch_direct", lambda *a, **k: direct_calls.append(1) or leboncoin.ScrapePage(blocked=True, error="HTTP 403: direct fetch blocked (DataDome)"))

    class FakeSession:
        def __init__(self, status):
            self.status = status
            self.calls = 0

        def get(self, url, **kw):
            self.calls += 1
            return SimpleNamespace(status_code=self.status, content=b"rate limited", headers={"Retry-After": "12"})

    # 429 retries reader cleanly once and does NOT fall through to direct
    s429 = FakeSession(429)
    res = leboncoin.fetch_page(s429, "rtx 3070")
    assert res.blocked and "HTTP 429" in (res.error or "") and s429.calls == 2 and direct_calls == []

    # 503 on reader + 403 on direct preserves the reader error instead of masking it
    s503 = FakeSession(503)
    res2 = leboncoin.fetch_page(s503, "rtx 3070")
    assert res2.blocked and "503" in (res2.error or "") and len(direct_calls) == 1

def test_direct_fetch_rotates_proxy_session_on_block(monkeypatch):
    from types import SimpleNamespace
    from app.scraping import leboncoin

    monkeypatch.setattr(leboncoin, "_active_proxy_url", "http://u:p_country-fr_session-aaaaaaaa_lifetime-30m@geo.iproyal.com:12321")
    monkeypatch.setattr(leboncoin, "_active_impersonate", leboncoin.IMPERSONATE_PROFILES[0])
    monkeypatch.setattr(leboncoin.time, "sleep", lambda *_: None)

    calls = []

    class FakeSession:
        def __init__(self, status):
            self.status = status

        def get(self, url, **kw):
            calls.append(url)
            if self.status == 403:
                return SimpleNamespace(status_code=403, content=b"blocked", headers={})
            body = b'<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"searchData":{"ads":[]}}}}</script>'
            return SimpleNamespace(status_code=200, content=body, headers={})

    sessions = [FakeSession(403), FakeSession(200)]
    monkeypatch.setattr(leboncoin, "make_session", lambda *a, **k: sessions.pop(0))

    res = leboncoin._fetch_direct(None, "pc portable")
    assert not res.blocked and res.error is None and len(calls) == 2
    assert "aaaaaaaa" not in leboncoin._active_proxy_url
    assert "_session-" in leboncoin._active_proxy_url
    assert leboncoin._active_impersonate == leboncoin.IMPERSONATE_PROFILES[1]
