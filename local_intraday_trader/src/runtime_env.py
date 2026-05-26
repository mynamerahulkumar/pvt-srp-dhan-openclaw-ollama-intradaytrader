#!/usr/bin/env python3
"""Shared runtime environment helpers."""

from __future__ import annotations

import json
import os
from pathlib import Path

from config_loader import REPO_ROOT

OPENCLAW_CONFIG = REPO_ROOT / ".openclaw-local" / "openclaw.json"
OPENCLAW_STATE = REPO_ROOT / ".openclaw-local" / "state"


def load_repo_dotenv() -> None:
    env_path = REPO_ROOT / ".env"
    try:
        from dotenv import load_dotenv

        if env_path.exists():
            load_dotenv(env_path)
    except ImportError:
        if not env_path.exists():
            return
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, val = line.partition("=")
                os.environ.setdefault(key.strip(), val.strip())


def gateway_token_from_config() -> str:
    if not OPENCLAW_CONFIG.exists():
        return ""
    try:
        data = json.loads(OPENCLAW_CONFIG.read_text(encoding="utf-8"))
        return str(data.get("gateway", {}).get("auth", {}).get("token", "")).strip()
    except Exception:
        return ""


def openclaw_env(gateway_url: str | None = None) -> dict[str, str]:
    load_repo_dotenv()
    env = os.environ.copy()
    env["OPENCLAW_CONFIG_PATH"] = str(OPENCLAW_CONFIG)
    env["OPENCLAW_STATE_DIR"] = str(OPENCLAW_STATE)
    token = os.environ.get("OPENCLAW_GATEWAY_TOKEN", "").strip() or gateway_token_from_config()
    if token:
        env["OPENCLAW_GATEWAY_TOKEN"] = token
    url = (gateway_url or os.environ.get("OPENCLAW_GATEWAY_URL", "")).strip()
    if not url:
        try:
            from config_loader import load_config

            url = load_config().openclaw_gateway_url
        except Exception:
            url = ""
    if url:
        env["OPENCLAW_GATEWAY_URL"] = url
    return env
