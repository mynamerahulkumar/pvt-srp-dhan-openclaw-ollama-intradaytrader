#!/usr/bin/env python3
"""APScheduler for morning Telegram brief."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from config_loader import load_config, load_dotenv_repo
from runtime_env import load_repo_dotenv

if TYPE_CHECKING:
    from config_loader import AppConfig

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None
_lock = threading.Lock()


def _parse_morning_time(time_str: str) -> tuple[int, int]:
    parts = time_str.strip().split(":")
    hour = int(parts[0]) if parts else 8
    minute = int(parts[1]) if len(parts) > 1 else 30
    return hour, minute


def _morning_job() -> None:
    load_repo_dotenv()
    load_dotenv_repo()
    logger.info("Starting scheduled morning intraday brief…")
    try:
        from daily_brief import run_morning_brief

        result = run_morning_brief()
        n = len(result.get("scan", {}).get("recommendations", []))
        logger.info("Morning brief completed: %s picks sent.", n)
        print(f"[scheduler] Morning brief sent ({n} picks).")
    except Exception as exc:
        logger.exception("Morning brief failed: %s", exc)
        print(f"[scheduler] Morning brief failed: {exc}")


def start_scheduler(cfg: AppConfig | None = None) -> BackgroundScheduler | None:
    global _scheduler
    with _lock:
        if _scheduler is not None:
            return _scheduler

        load_repo_dotenv()
        load_dotenv_repo()
        cfg = cfg or load_config()

        if not cfg.telegram_enabled or not cfg.telegram_morning_enabled:
            return None

        from telegram_notify import credentials_ok

        if not credentials_ok():
            print("[scheduler] Telegram not configured; morning job disabled.")
            return None

        hour, minute = _parse_morning_time(cfg.effective_morning_time())
        day_of_week = "mon-fri" if cfg.telegram_weekdays_only else "*"

        _scheduler = BackgroundScheduler(timezone=cfg.telegram_timezone)
        _scheduler.add_job(
            _morning_job,
            CronTrigger(
                hour=hour,
                minute=minute,
                day_of_week=day_of_week,
                timezone=cfg.telegram_timezone,
            ),
            id="morning_intraday_brief",
            replace_existing=True,
        )
        _scheduler.start()
        print(
            f"[scheduler] Morning brief scheduled at {hour:02d}:{minute:02d} "
            f"({cfg.telegram_timezone}, days={day_of_week})"
        )
        return _scheduler


def stop_scheduler() -> None:
    global _scheduler
    with _lock:
        if _scheduler is not None:
            _scheduler.shutdown(wait=False)
            _scheduler = None
