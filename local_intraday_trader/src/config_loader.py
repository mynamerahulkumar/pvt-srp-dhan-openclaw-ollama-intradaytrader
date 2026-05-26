#!/usr/bin/env python3
"""Load intraday trader configuration from YAML and environment."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

BASE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE_DIR.parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config.yaml"


@dataclass
class AppConfig:
    top_n: int = 5
    candidate_pool: int = 20
    auto_refresh_seconds: int = 120
    price_only_refresh: bool = True
    ollama_model: str = "qwen3.5:4b"
    ollama_model_fallback: str = "qwen2.5:7b"
    context_tokens: int = 32768
    use_thinking: bool = False
    search_max_results: int = 8
    search_query_template: str = (
        "NSE India intraday stocks today top movers news {date}"
    )
    search_query_template_next_session: str = (
        "NSE India intraday stocks to watch next session {date} premarket outlook"
    )
    allow_when_closed: bool = True
    use_reference_close_after_hours: bool = True
    auto_scan_on_startup: bool = True
    allow_llm_without_quotes: bool = True
    default_sl_pct: float = 0.6
    default_tp_pct: float = 1.2
    min_risk_reward: float = 1.5
    exchange_segment: str = "NSE_EQ"
    instrument_type: str = "EQUITY"
    scrip_cache_hours: int = 24
    watchlist_fallback: list[str] = field(
        default_factory=lambda: [
            "RELIANCE",
            "HDFCBANK",
            "INFY",
            "TCS",
            "ICICIBANK",
        ]
    )
    config_path: Path = DEFAULT_CONFIG_PATH
    prefer_direct_scan: bool = True
    openclaw_gateway_url: str = ""
    telegram_enabled: bool = True
    telegram_morning_enabled: bool = True
    telegram_morning_time: str = "08:30"
    telegram_timezone: str = "Asia/Kolkata"
    telegram_weekdays_only: bool = True
    telegram_parse_mode: str = "HTML"

    def effective_model(self) -> str:
        return os.environ.get("OLLAMA_MODEL", self.ollama_model).strip()

    def effective_top_n(self) -> int:
        raw = os.environ.get("TOP_N", "").strip()
        return int(raw) if raw.isdigit() else self.top_n

    def effective_sl_pct(self) -> float:
        raw = os.environ.get("SL_PCT", "").strip()
        return float(raw) if raw else self.default_sl_pct

    def effective_tp_pct(self) -> float:
        raw = os.environ.get("TP_PCT", "").strip()
        return float(raw) if raw else self.default_tp_pct

    def effective_morning_time(self) -> str:
        raw = os.environ.get("TELEGRAM_MORNING_TIME", "").strip()
        return raw or self.telegram_morning_time


def _deep_get(data: dict[str, Any], *keys: str, default: Any = None) -> Any:
    cur: Any = data
    for key in keys:
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
    return cur


def load_config(config_path: Path | None = None) -> AppConfig:
    path = config_path or DEFAULT_CONFIG_PATH
    raw: dict[str, Any] = {}
    if path.exists():
        with path.open(encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}

    cfg = AppConfig(config_path=path)
    cfg.top_n = int(_deep_get(raw, "recommendations", "top_n", default=cfg.top_n))
    cfg.candidate_pool = int(
        _deep_get(raw, "recommendations", "candidate_pool", default=cfg.candidate_pool)
    )
    cfg.auto_refresh_seconds = int(
        _deep_get(raw, "refresh", "auto_refresh_seconds", default=cfg.auto_refresh_seconds)
    )
    cfg.price_only_refresh = bool(
        _deep_get(raw, "refresh", "price_only_refresh", default=cfg.price_only_refresh)
    )
    cfg.ollama_model = str(_deep_get(raw, "ollama", "model", default=cfg.ollama_model))
    cfg.ollama_model_fallback = str(
        _deep_get(raw, "ollama", "model_fallback", default=cfg.ollama_model_fallback)
    )
    cfg.context_tokens = int(
        _deep_get(raw, "ollama", "context_tokens", default=cfg.context_tokens)
    )
    cfg.use_thinking = bool(_deep_get(raw, "ollama", "use_thinking", default=cfg.use_thinking))
    cfg.search_max_results = int(
        _deep_get(raw, "search", "max_results", default=cfg.search_max_results)
    )
    cfg.search_query_template = str(
        _deep_get(raw, "search", "query_template", default=cfg.search_query_template)
    )
    cfg.search_query_template_next_session = str(
        _deep_get(
            raw,
            "search",
            "query_template_next_session",
            default=cfg.search_query_template_next_session,
        )
    )
    cfg.allow_when_closed = bool(
        _deep_get(raw, "scan", "allow_when_closed", default=cfg.allow_when_closed)
    )
    cfg.use_reference_close_after_hours = bool(
        _deep_get(
            raw,
            "scan",
            "use_reference_close_after_hours",
            default=cfg.use_reference_close_after_hours,
        )
    )
    cfg.auto_scan_on_startup = bool(
        _deep_get(raw, "scan", "auto_scan_on_startup", default=cfg.auto_scan_on_startup)
    )
    cfg.allow_llm_without_quotes = bool(
        _deep_get(
            raw,
            "scan",
            "allow_llm_without_quotes",
            default=cfg.allow_llm_without_quotes,
        )
    )
    cfg.default_sl_pct = float(
        _deep_get(raw, "risk", "default_sl_pct", default=cfg.default_sl_pct)
    )
    cfg.default_tp_pct = float(
        _deep_get(raw, "risk", "default_tp_pct", default=cfg.default_tp_pct)
    )
    cfg.min_risk_reward = float(
        _deep_get(raw, "risk", "min_risk_reward", default=cfg.min_risk_reward)
    )
    cfg.exchange_segment = str(
        _deep_get(raw, "dhan", "exchange_segment", default=cfg.exchange_segment)
    )
    cfg.instrument_type = str(
        _deep_get(raw, "dhan", "instrument_type", default=cfg.instrument_type)
    )
    cfg.scrip_cache_hours = int(
        _deep_get(raw, "dhan", "scrip_cache_hours", default=cfg.scrip_cache_hours)
    )
    fallback = _deep_get(raw, "watchlist_fallback", default=cfg.watchlist_fallback)
    if isinstance(fallback, list):
        cfg.watchlist_fallback = [str(s).upper().strip() for s in fallback if str(s).strip()]

    cfg.prefer_direct_scan = bool(
        _deep_get(raw, "openclaw", "prefer_direct_scan", default=cfg.prefer_direct_scan)
    )
    cfg.openclaw_gateway_url = str(
        _deep_get(raw, "openclaw", "gateway_url", default=cfg.openclaw_gateway_url)
    ).strip()
    env_gateway = os.environ.get("OPENCLAW_GATEWAY_URL", "").strip()
    if env_gateway:
        cfg.openclaw_gateway_url = env_gateway
    cfg.telegram_enabled = bool(_deep_get(raw, "telegram", "enabled", default=cfg.telegram_enabled))
    cfg.telegram_morning_enabled = bool(
        _deep_get(raw, "telegram", "morning_enabled", default=cfg.telegram_morning_enabled)
    )
    cfg.telegram_morning_time = str(
        _deep_get(raw, "telegram", "morning_time", default=cfg.telegram_morning_time)
    )
    cfg.telegram_timezone = str(
        _deep_get(raw, "telegram", "timezone", default=cfg.telegram_timezone)
    )
    cfg.telegram_weekdays_only = bool(
        _deep_get(raw, "telegram", "weekdays_only", default=cfg.telegram_weekdays_only)
    )
    cfg.telegram_parse_mode = str(
        _deep_get(raw, "telegram", "parse_mode", default=cfg.telegram_parse_mode)
    )

    return cfg


def load_dotenv_repo() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    env_path = REPO_ROOT / ".env"
    if env_path.exists():
        load_dotenv(env_path)
