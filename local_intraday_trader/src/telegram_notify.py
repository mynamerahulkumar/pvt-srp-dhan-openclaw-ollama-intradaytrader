#!/usr/bin/env python3
"""Format and send intraday recommendations via Telegram Bot API."""

from __future__ import annotations

import html
import os
from typing import Any

import requests

TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"
MAX_MESSAGE_LEN = 4096


def bot_token() -> str:
    return (
        os.environ.get("TELEGRAM_TOKEN_ID", "").strip()
        or os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    )


def chat_id() -> str:
    return os.environ.get("TELEGRAM_CHAT_ID", "").strip()


def credentials_ok() -> bool:
    return bool(bot_token() and chat_id())


def _esc(text: str) -> str:
    return html.escape(str(text), quote=False)


def format_recommendations(payload: dict[str, Any]) -> str:
    """Build HTML message for Telegram."""
    target_label = payload.get("target_session_label") or "Today"
    target_date = payload.get("target_trading_date") or ""
    price_basis = payload.get("price_basis") or "live"
    lines = [
        "<b>Intraday picks</b>",
        f"For: <b>{_esc(target_label)}</b>"
        + (f" ({_esc(target_date)})" if target_date else ""),
        f"Generated: {_esc((payload.get('generated_at') or '')[:19])}",
        f"Market now: <b>{_esc(str(payload.get('market_session', 'n/a')).upper())}</b>",
        f"Prices: {_esc(price_basis)}",
        f"Model: {_esc(payload.get('model', ''))}",
        "",
    ]
    recs = payload.get("recommendations") or []
    if not recs:
        lines.append("No recommendations passed risk filters.")
    for i, rec in enumerate(recs, 1):
        side = str(rec.get("side", "BUY")).upper()
        side_tag = "BUY" if side == "BUY" else "SELL"
        rationale = str(rec.get("rationale", ""))[:120]
        lines.extend(
            [
                f"<b>{i}. {_esc(rec.get('symbol', ''))}</b> — {side_tag}",
                f"LTP ₹{rec.get('ltp', 0)} | Entry ₹{rec.get('entry', 0)}",
                f"TP ₹{rec.get('tp', 0)} | SL ₹{rec.get('sl', 0)}",
                f"Conf {float(rec.get('confidence', 0)) * 100:.0f}% | R:R {rec.get('risk_reward', '—')}",
                f"<i>{_esc(rationale)}</i>",
                "",
            ]
        )
    lines.append("<i>Not financial advice. Paper trade only.</i>")
    text = "\n".join(lines)
    if len(text) > MAX_MESSAGE_LEN:
        text = text[: MAX_MESSAGE_LEN - 20] + "\n… (truncated)"
    return text


def send_message(text: str, parse_mode: str = "HTML") -> dict[str, Any]:
    if not credentials_ok():
        raise RuntimeError(
            "Telegram not configured. Set TELEGRAM_TOKEN_ID (or TELEGRAM_BOT_TOKEN) "
            "and TELEGRAM_CHAT_ID in .env"
        )
    url = TELEGRAM_API.format(token=bot_token())
    resp = requests.post(
        url,
        json={
            "chat_id": chat_id(),
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        },
        timeout=30,
    )
    data = resp.json()
    if not data.get("ok"):
        desc = data.get("description", resp.text)
        raise RuntimeError(f"Telegram API error: {desc}")
    return data


def send_recommendations(payload: dict[str, Any], parse_mode: str = "HTML") -> dict[str, Any]:
    text = format_recommendations(payload)
    return send_message(text, parse_mode=parse_mode)
