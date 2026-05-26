#!/usr/bin/env python3
"""Morning brief: full intraday scan + Telegram delivery."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from config_loader import load_config, load_dotenv_repo
from intraday_engine import run_scan
from runtime_env import load_repo_dotenv
from telegram_notify import credentials_ok, send_recommendations


def run_morning_brief(output_dir: Path | None = None) -> dict[str, Any]:
    load_repo_dotenv()
    load_dotenv_repo()
    cfg = load_config()

    if not credentials_ok():
        raise RuntimeError(
            "Telegram credentials missing. Set TELEGRAM_TOKEN_ID and TELEGRAM_CHAT_ID."
        )

    if output_dir is None:
        from AI_Web_Assistant import prepare_run_directories

        _, _, output_dir = prepare_run_directories()

    payload = run_scan(
        output_dir=output_dir,
        config_path=cfg.config_path,
        price_only=False,
    )
    telegram_result = send_recommendations(
        payload,
        parse_mode=cfg.telegram_parse_mode,
    )
    return {
        "scan": payload,
        "telegram": telegram_result,
        "output_dir": str(output_dir),
    }


def main() -> int:
    try:
        result = run_morning_brief()
        n = len(result["scan"].get("recommendations", []))
        print(f"Morning brief sent to Telegram ({n} picks).")
        print(f"Output: {result['output_dir']}")
        return 0
    except Exception as exc:
        print(f"Morning brief failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
