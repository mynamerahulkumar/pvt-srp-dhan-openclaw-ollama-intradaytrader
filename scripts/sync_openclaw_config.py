#!/usr/bin/env python3
"""Patch .openclaw-local/openclaw.json with Telegram settings from .env."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO_ROOT / ".openclaw-local" / "openclaw.json"
ENV_PATH = REPO_ROOT / ".env"


def load_env() -> None:
    if not ENV_PATH.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(ENV_PATH)
    except ImportError:
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip())


def main() -> int:
    load_env()
    token = (
        os.environ.get("TELEGRAM_TOKEN_ID", "").strip()
        or os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    )
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

    if not token:
        print("Missing TELEGRAM_TOKEN_ID or TELEGRAM_BOT_TOKEN in .env", file=sys.stderr)
        return 1

    data: dict = {}
    if CONFIG_PATH.exists():
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

    channels = data.setdefault("channels", {})
    tg = channels.setdefault("telegram", {})
    tg["enabled"] = True
    tg["botToken"] = token
    tg["dmPolicy"] = "allowlist"
    if chat_id:
        tg["allowFrom"] = [chat_id]

    cron = data.setdefault("cron", {})
    cron.setdefault("enabled", True)
    cron.setdefault("maxConcurrentRuns", 1)

    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"Updated {CONFIG_PATH}")
    if chat_id:
        print(f"  telegram.allowFrom = [{chat_id}]")
    else:
        print("  Warning: TELEGRAM_CHAT_ID not set; allowFrom unchanged")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
