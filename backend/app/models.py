from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Porsay "Colissimo" prices (https://porsay.com/fr/pricing/). A parcel pays the first tier it fits in.
DEFAULT_PORSAY_TARIFF = [
    {"max_kg": 1, "price_eur": 23.80},   # 0.5 kg and 1 kg
    {"max_kg": 2, "price_eur": 27.25},
    {"max_kg": 5, "price_eur": 41.87},
    {"max_kg": 10, "price_eur": 72.87},
    {"max_kg": 20, "price_eur": 129.87},
    {"max_kg": 30, "price_eur": 186.87},
]
DEFAULT_PORSAY_PER_KG_OVER = 5.7  # slope of the 20 -> 30 kg step
# What earlier versions stored as defaults; upgraded in place by init_db.
LEGACY_PORSAY_TARIFF = [
    {"max_kg": 1, "price_eur": 40.0}, {"max_kg": 2, "price_eur": 52.0}, {"max_kg": 5, "price_eur": 70.0},
    {"max_kg": 10, "price_eur": 115.0}, {"max_kg": 15, "price_eur": 150.0}, {"max_kg": 20, "price_eur": 180.0},
    {"max_kg": 25, "price_eur": 210.0}, {"max_kg": 30, "price_eur": 240.0},
]


class Settings(Base):
    __tablename__ = "settings"

    id = Column(Integer, primary_key=True, default=1)

    porsay_address = Column(String(500), default="")
    eur_dzd_parallel = Column(Float, default=280.0)
    eur_dzd_official = Column(Float, default=151.2)

    llm_enabled = Column(Boolean, default=True)
    llm_provider = Column(String(50), default="openrouter")
    llm_api_key = Column(String(500), default="")
    llm_model = Column(String(200), default="google/gemini-2.0-flash-lite-001")

    # Which model does which job (all through OpenRouter). AI never runs during scans: only on demand
    # for the top ads of the Hot deals / Fresh ads views (see intelligence/enrich.py).
    spec_model = Column(String(200), default="inclusionai/ling-3.2-flash:free")  # fills specs + product description
    dz_price_enabled = Column(Boolean, default=True)
    gemini_model = Column(String(100), default="nvidia/nemotron-3-ultra-550b-a55b:free")  # Algerian price (web search)
    verdict_model = Column(String(100), default="anthropic/claude-haiku-5.5")
    dz_lookups_per_day = Column(Integer, default=30)  # spending cap on web-search price lookups

    # Telegram deal alerts
    telegram_enabled = Column(Boolean, default=False)
    telegram_bot_token = Column(String(200), default="")
    telegram_chat_id = Column(String(60), default="")
    notify_min_verdict = Column(String(20), default="good")  # good | great
    notify_max_per_run = Column(Integer, default=5)
    max_ad_age_hours = Column(Integer, default=336)  # "fresh" = younger than this (14 days)
    quiet_start_hour = Column(Integer, nullable=True)  # Algeria time (UTC+1); no alerts in this window
    quiet_end_hour = Column(Integer, nullable=True)
    telegram_update_offset = Column(Integer, default=0)  # getUpdates cursor for button presses
    system_alert_state = Column(JSON, default=dict)  # {kind: last_alert_iso} for health alerts

    # Resale model (see intelligence/verdict.py)
    resale_haircut_pct = Column(Float, default=10.0)  # asking price -> realistic selling price
    avg_discount_pct = Column(Float, default=6.0)  # discount sellers really accept (learned from outcomes)
    alert_pickup_only = Column(Boolean, default=False)  # also alert on ads that cannot be shipped

    transfer_fee_eur = Column(Float, default=0.0)

    porsay_tariff = Column(JSON, default=lambda: list(DEFAULT_PORSAY_TARIFF))
    porsay_per_kg_over = Column(Float, default=DEFAULT_PORSAY_PER_KG_OVER)
    porsay_handling_eur = Column(Float, default=0.0)
    default_packaging_kg = Column(Float, default=0.3)
    laptop_weight_kg = Column(Float, default=2.5)
    gpu_weight_kg = Column(Float, default=1.8)
    laptop_box_cm = Column(JSON, default=lambda: [40, 30, 8])
    gpu_box_cm = Column(JSON, default=lambda: [35, 20, 10])

    auto_check_enabled = Column(Boolean, default=True)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class Search(Base):
    __tablename__ = "searches"

    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    keyword = Column(String(300), default="")

    # hardware criteria (all optional)
    cpu = Column(String(120), default="")
    cpu_family = Column(String(60), default="")
    ram_min = Column(Integer, nullable=True)
    storage_min = Column(Integer, nullable=True)  # GB
    gpu = Column(String(120), default="")
    screen_min = Column(Float, nullable=True)
    screen_max = Column(Float, nullable=True)

    # price / meta
    price_min = Column(Float, nullable=True)
    price_max = Column(Float, nullable=True)
    brand = Column(String(80), default="")
    condition = Column(String(40), default="")
    location = Column(String(120), default="")
    shipping_available = Column(Boolean, default=False)
    include_missing_specs = Column(Boolean, default=True)
    category = Column(String(20), default="")
    kind = Column(String(10), default="laptop")  # laptop | gpu

    # behaviour
    tier = Column(String(20), default="standard")  # standard | sniper
    owner_type = Column(String(20), default="")  # "" | private | pro
    last_seen_pub_at = Column(DateTime, nullable=True)  # UTC high-water mark of newest non-boosted ad
    auto_check_enabled = Column(Boolean, default=False)
    interval = Column(String(20), default="daily")  # 5m | 10m | 15m | 30m | 1h | 2h | 4h | 6h | 12h | daily
    notify_telegram = Column(Boolean, default=True)
    # your own good-price range for this search (EUR, after negotiation); see intelligence/target.py
    target_min_eur = Column(Float, nullable=True)
    target_max_eur = Column(Float, nullable=True)
    nego_discount_pct = Column(Float, nullable=True)  # expected discount from negotiating (default 15)
    near_margin_pct = Column(Float, nullable=True)  # "near" = up to this % above the top of the range (default 15)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    last_run_at = Column(DateTime, nullable=True)
    last_run_status = Column(String(30), nullable=True)
    last_cycle_slot = Column(DateTime, nullable=True)

    runs = relationship("Run", back_populates="search", cascade="all, delete-orphan")
    links = relationship("SearchListing", back_populates="search", cascade="all, delete-orphan")


class Run(Base):
    __tablename__ = "runs"

    id = Column(Integer, primary_key=True)
    search_id = Column(Integer, ForeignKey("searches.id", ondelete="CASCADE"), nullable=False, index=True)
    trigger = Column(String(20), default="manual")  # manual | auto
    status = Column(String(20), default="running")  # running | success | failed | blocked
    started_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime, nullable=True)
    queries_total = Column(Integer, default=0)
    results_total = Column(Integer, default=0)
    new_count = Column(Integer, default=0)
    updated_count = Column(Integer, default=0)
    skipped_count = Column(Integer, default=0)
    datadome_blocked = Column(Boolean, default=False)
    alerts_sent = Column(Integer, default=0)
    pages_attempted = Column(Integer, default=0)
    pages_ok = Column(Integer, default=0)
    pages_blocked = Column(Integer, default=0)
    pages_failed = Column(Integer, default=0)
    fetch_strategy = Column(String(30), default="")
    stop_reason = Column(String(40), default="")
    error = Column(Text, nullable=True)

    search = relationship("Search", back_populates="runs")


class Listing(Base):
    __tablename__ = "listings"

    id = Column(Integer, primary_key=True)
    list_id = Column(String(60), unique=True, index=True, nullable=True)
    url = Column(String(700), index=True, default="")
    subject = Column(String(500), default="")
    price_cents = Column(Integer, nullable=True)
    price_eur = Column(Float, nullable=True)
    category_id = Column(String(20), index=True, default="")
    city = Column(String(120), default="")
    zipcode = Column(String(20), default="")
    department = Column(String(120), default="")
    brand = Column(String(120), default="")
    condition = Column(String(60), default="")
    description = Column(Text, default="")
    images = Column(JSON, default=list)
    first_publication_date = Column(String(40), default="")
    is_boosted = Column(Boolean, default=False)
    is_pro = Column(Boolean, default=False)

    # extraction
    specs = Column(JSON, default=dict)
    spec_confidence = Column(JSON, default=dict)
    spec_method = Column(JSON, default=dict)
    ai_description = Column(Text, default="")  # what the product is, written by the spec model
    spec_notes = Column(JSON, default=dict)  # {"model", "at", "evidence": {field: why}}
    model_key = Column(String(160), index=True, default="")

    # intelligence (cached)
    market_low_eur = Column(Float, nullable=True)
    market_median_eur = Column(Float, nullable=True)
    market_high_eur = Column(Float, nullable=True)
    market_confidence = Column(String(20), nullable=True)
    market_samples = Column(Integer, default=0)
    deal_score = Column(Float, nullable=True)
    deal_label = Column(String(20), nullable=True)
    match_score = Column(Float, nullable=True)
    acquisition_score = Column(Float, nullable=True)

    # Algerian market comparison (cached from DzPrice)
    dz_price_low_dzd = Column(Float, nullable=True)
    dz_price_median_dzd = Column(Float, nullable=True)
    dz_price_high_dzd = Column(Float, nullable=True)
    dz_landed_dzd = Column(Float, nullable=True)
    dz_saving_pct = Column(Float, nullable=True)
    dz_confidence = Column(String(20), nullable=True)
    dz_query = Column(String(300), default="")
    dz_sources = Column(JSON, default=list)
    # Honest AI verdict (resale margin in Algeria); see intelligence/verdict.py
    ai_verdict = Column(JSON, nullable=True)
    ai_verdict_label = Column(String(20), nullable=True)
    ai_profit_eur = Column(Float, nullable=True)
    notified_at = Column(DateTime, nullable=True)  # Telegram alert sent
    tg_seen_at = Column(DateTime, nullable=True)  # its card was shown in Telegram (alert or browser)
    target_alerted_at = Column(DateTime, nullable=True)  # "at / near your price" alert sent
    target_alerted_eur = Column(Float, nullable=True)  # its price then (a later drop alerts again)
    first_seen_latency_sec = Column(Float, nullable=True)  # first_seen_at - ad_published_at
    alert_latency_sec = Column(Float, nullable=True)  # alert_sent_at - ad_published_at
    missing_scans = Column(Integer, default=0)  # scans in a row where it should have appeared but did not
    price_alerted_eur = Column(Float, nullable=True)  # price when the last alert went out (price-drop re-alert)

    # freshness / availability (see intelligence/freshness.py)
    index_date = Column(String(40), default="")  # last bump on Leboncoin
    seller_id = Column(String(60), default="")
    fingerprint = Column(String(300), index=True, default="")
    repost_of_id = Column(Integer, nullable=True)
    repost_count = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    last_checked_at = Column(DateTime, nullable=True)
    gone_at = Column(DateTime, nullable=True)
    freshness_score = Column(Float, nullable=True)
    ship_ok = Column(String(10), nullable=True)  # yes | no | unknown
    screen_skip = Column(String(200), default="")  # why the free pre-checks rejected it (empty = fine)
    risk_flags = Column(JSON, default=list)
    profit_ask_eur = Column(Float, nullable=True)  # conservative profit (buying at the asking price)

    # deal pipeline (Telegram buttons)
    pipeline_status = Column(String(20), default="")  # contacted | bought | shipped | sold | skipped | losing | good
    is_favorite = Column(Boolean, default=False)
    bought_price_eur = Column(Float, nullable=True)
    sold_price_dzd = Column(Float, nullable=True)
    pipeline_updated_at = Column(DateTime, nullable=True)

    raw = Column(JSON, default=dict)
    first_seen_at = Column(DateTime, default=utcnow)
    last_seen_at = Column(DateTime, default=utcnow)
    last_analyzed_at = Column(DateTime, nullable=True)

    links = relationship("SearchListing", back_populates="listing", cascade="all, delete-orphan")
    snapshots = relationship("PriceSnapshot", back_populates="listing", cascade="all, delete-orphan")
    negotiations = relationship("Negotiation", back_populates="listing", cascade="all, delete-orphan")
    tg_messages = relationship("TgMessage", back_populates="listing", cascade="all, delete-orphan")


class SearchListing(Base):
    __tablename__ = "search_listings"
    __table_args__ = (UniqueConstraint("search_id", "listing_id", name="uq_search_listing"),)

    id = Column(Integer, primary_key=True)
    search_id = Column(Integer, ForeignKey("searches.id", ondelete="CASCADE"), nullable=False, index=True)
    listing_id = Column(Integer, ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("runs.id", ondelete="SET NULL"), nullable=True, index=True)
    found_at = Column(DateTime, default=utcnow)

    search = relationship("Search", back_populates="links")
    listing = relationship("Listing", back_populates="links")


class PriceSnapshot(Base):
    __tablename__ = "price_snapshots"

    id = Column(Integer, primary_key=True)
    listing_id = Column(Integer, ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True)
    price_eur = Column(Float, nullable=True)
    run_id = Column(Integer, ForeignKey("runs.id", ondelete="SET NULL"), nullable=True)
    observed_at = Column(DateTime, default=utcnow, index=True)

    listing = relationship("Listing", back_populates="snapshots")


class Negotiation(Base):
    __tablename__ = "negotiations"

    id = Column(Integer, primary_key=True)
    listing_id = Column(Integer, ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True)
    batch_id = Column(String(40), nullable=True, index=True)
    tone = Column(String(20), default="friendly")
    ask_price_eur = Column(Float, nullable=True)
    offer_price_eur = Column(Float, nullable=True)
    target_price_eur = Column(Float, nullable=True)
    max_price_eur = Column(Float, nullable=True)
    message_fr = Column(Text, default="")
    model = Column(String(120), default="")
    created_at = Column(DateTime, default=utcnow)

    listing = relationship("Listing", back_populates="negotiations")


class ImportBatch(Base):
    __tablename__ = "import_batches"

    id = Column(Integer, primary_key=True)
    search_id = Column(Integer, ForeignKey("searches.id", ondelete="CASCADE"), nullable=False, index=True)
    filename = Column(String(300), default="")
    rows_total = Column(Integer, default=0)
    rows_imported = Column(Integer, default=0)
    rows_skipped = Column(Integer, default=0)
    status = Column(String(20), default="success")
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow)


class LlmCache(Base):
    __tablename__ = "llm_cache"

    id = Column(Integer, primary_key=True)
    cache_key = Column(String(64), unique=True, index=True, nullable=False)
    kind = Column(String(40), default="")
    response = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow)


class DzPrice(Base):
    """Cached Algerian market price per laptop configuration (one Gemini lookup each)."""

    __tablename__ = "dz_prices"

    id = Column(Integer, primary_key=True)
    cache_key = Column(String(200), unique=True, index=True, nullable=False)
    query = Column(String(300), default="")
    low_dzd = Column(Float, nullable=True)
    median_dzd = Column(Float, nullable=True)
    high_dzd = Column(Float, nullable=True)
    confidence = Column(String(20), default="low")
    sources = Column(JSON, default=list)
    note = Column(Text, default="")
    ok = Column(Boolean, default=False)
    manual = Column(Boolean, default=False)  # user-entered price: never overwritten by Gemini
    kind = Column(String(10), default="laptop")
    source = Column(String(40), default="")
    sample_count = Column(Integer, nullable=True)
    asof_date = Column(String(20), default="")
    label = Column(String(30), default="")
    fetched_at = Column(DateTime, default=utcnow)


class TgMessage(Base):
    """A Telegram message sent about an ad, so it can be removed when the ad expires or leaves Leboncoin."""

    __tablename__ = "tg_messages"

    id = Column(Integer, primary_key=True)
    listing_id = Column(Integer, ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True)
    message_id = Column(Integer, nullable=False)
    is_photo = Column(Boolean, default=False)
    sent_at = Column(DateTime, default=utcnow, index=True)

    listing = relationship("Listing", back_populates="tg_messages")
