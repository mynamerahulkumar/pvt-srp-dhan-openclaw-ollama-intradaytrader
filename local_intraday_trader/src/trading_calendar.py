#!/usr/bin/env python3
"""NSE trading session calendar (IST)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)
PREOPEN_START = time(9, 0)


@dataclass(frozen=True)
class ScanTarget:
    trading_date: date
    session_label: str
    market_session: str
    is_after_hours: bool
    calendar_today: date


def _now_ist(when: datetime | None = None) -> datetime:
    return when if when is not None else datetime.now(IST)


def _next_weekday(d: date) -> date:
    nxt = d + timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += timedelta(days=1)
    return nxt


def market_session_ist(when: datetime | None = None) -> str:
    now = _now_ist(when)
    if now.weekday() >= 5:
        return "closed"
    t = now.time()
    if PREOPEN_START <= t < MARKET_OPEN:
        return "preopen"
    if MARKET_OPEN <= t <= MARKET_CLOSE:
        return "open"
    return "closed"


def is_after_hours(when: datetime | None = None) -> bool:
    now = _now_ist(when)
    if now.weekday() >= 5:
        return True
    t = now.time()
    return t > MARKET_CLOSE or t < PREOPEN_START


def next_trading_day(when: datetime | None = None) -> date:
    """Date of the NSE session these picks are for."""
    now = _now_ist(when)
    today = now.date()
    session = market_session_ist(now)

    if now.weekday() >= 5:
        days_ahead = (7 - now.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 1
        monday = today + timedelta(days=days_ahead)
        while monday.weekday() >= 5:
            monday += timedelta(days=1)
        return monday

    if session == "closed" and now.time() > MARKET_CLOSE:
        return _next_weekday(today)

    return today


def target_session_label(when: datetime | None = None) -> str:
    now = _now_ist(when)
    target = next_trading_day(now)
    today = now.date()

    if target == today:
        return "Today"

    if target == today + timedelta(days=1) and target.weekday() < 5:
        return f"Tomorrow ({target.strftime('%a %d %b')})"

    return target.strftime("%A (%d %b)")


def format_date_iso(d: date) -> str:
    return d.strftime("%Y-%m-%d")


def get_scan_target(when: datetime | None = None) -> ScanTarget:
    now = _now_ist(when)
    target = next_trading_day(now)
    return ScanTarget(
        trading_date=target,
        session_label=target_session_label(now),
        market_session=market_session_ist(now),
        is_after_hours=is_after_hours(now),
        calendar_today=now.date(),
    )
