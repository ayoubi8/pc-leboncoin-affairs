"""Read-only API endpoints for the 7-day Dealsfinder profitability experiment, plus Telegram summary relay."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import DATA_DIR
from ..db import get_db
from ..notify import telegram
from .helpers import get_settings

router = APIRouter(prefix="/api/experiment", tags=["experiment"])

SECRET_KEYS = {
    "telegram_bot_token",
    "llm_api_key",
    "openrouter_api_key",
    "password",
    "app_password",
    "secret",
    "token",
    "api_key",
    "cron_secret",
    "ssh_key",
}


def get_experiment_dir() -> Path:
    return Path(os.getenv("EXPERIMENT_DIR") or (DATA_DIR / "experiment"))


def _sanitize(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _sanitize(v) for k, v in obj.items() if k.lower() not in SECRET_KEYS}
    if isinstance(obj, list):
        return [_sanitize(item) for item in obj]
    return obj


def _empty_state() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "status": "not_started",
        "current_day": 0,
        "max_days": 7,
        "exploration_cutoff_day": 4,
        "last_run_date": None,
        "last_run_at": None,
        "last_gemini_run_date": None,
        "exchange_rate_dzd_per_eur": 280.0,
        "shipping_eur": 40.0,
        "extra_fees_eur": 15.0,
        "min_margin_pct": 15.0,
        "conservative_factor": 0.90,
        "categories": [],
        "kept_categories": [],
        "dropped_categories": [],
        "seen_profitable_listing_ids": [],
        "dz_research": [],
        "latest_deals": [],
        "missing_price_count": 0,
        "decision_log": [],
    }


@router.get("/state")
def get_experiment_state() -> dict[str, Any]:
    path = get_experiment_dir() / "deals_state.json"
    if not path.is_file():
        return _empty_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Failed to read experiment state: {type(exc).__name__}")
    return _sanitize(data)


@router.get("/runs/{day}")
def get_experiment_run(day: int) -> dict[str, Any]:
    if day < 1 or day > 30:
        raise HTTPException(status_code=422, detail="day must be between 1 and 30")
    path = get_experiment_dir() / "runs" / f"day_{day}.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"Run day {day} not found")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Failed to read run day {day}: {type(exc).__name__}")
    return _sanitize(data)


class TelegramSummaryPayload(BaseModel):
    lines: list[str] = Field(..., min_length=1, max_length=10)


@router.post("/summary/telegram")
def send_telegram_summary(payload: TelegramSummaryPayload, db: Session = Depends(get_db)) -> dict[str, Any]:
    settings = get_settings(db)
    if not settings.telegram_enabled:
        return {"ok": False, "error": "Telegram is disabled in Settings"}
    text = "\n".join(line.strip() for line in payload.lines if line.strip())
    if not text:
        raise HTTPException(status_code=422, detail="Summary text is empty")
    result = telegram.send_message(settings, text)
    return {"ok": bool(result.get("ok")), "error": result.get("error")}
