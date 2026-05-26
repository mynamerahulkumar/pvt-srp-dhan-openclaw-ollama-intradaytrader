#!/usr/bin/env python3
"""Start Intraday Trader: preflight, OpenClaw gateway, scheduler, Streamlit UI."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
APP_DIR = REPO_ROOT / "local_intraday_trader"
SRC_DIR = APP_DIR / "src"
STREAMLIT_APP = SRC_DIR / "streamlit_app.py"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from config_loader import load_config
from runtime_env import OPENCLAW_CONFIG, OPENCLAW_STATE, load_repo_dotenv, openclaw_env
from scheduler import start_scheduler, stop_scheduler

gateway_proc: subprocess.Popen | None = None


def check_ollama() -> bool:
    try:
        import urllib.request

        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False


def check_dhan() -> bool:
    return bool(os.environ.get("DHAN_CLIENT_CODE") and os.environ.get("DHAN_TOKEN_ID"))


def check_dhanhq_package() -> bool:
    try:
        import dhanhq  # noqa: F401

        return True
    except ImportError:
        return False


def check_telegram() -> tuple[bool, str]:
    from telegram_notify import credentials_ok

    if credentials_ok():
        return True, "OK"
    token = os.environ.get("TELEGRAM_TOKEN_ID") or os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        return False, "missing bot token"
    return False, "missing TELEGRAM_CHAT_ID"


def shutil_which(cmd: str) -> str | None:
    from shutil import which

    return which(cmd)


def start_gateway() -> subprocess.Popen | None:
    if not shutil_which("openclaw"):
        print("Warning: openclaw CLI not found. UI will use direct Python runner.")
        return None
    OPENCLAW_STATE.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        ["openclaw", "gateway", "--force"],
        cwd=str(REPO_ROOT),
        env=openclaw_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    print("Starting OpenClaw gateway…")
    import time

    time.sleep(3)
    return proc


def stop_gateway() -> None:
    global gateway_proc
    if gateway_proc and gateway_proc.poll() is None:
        gateway_proc.terminate()
        try:
            gateway_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            gateway_proc.kill()
    gateway_proc = None


def run_streamlit() -> int:
    streamlit = shutil_which("streamlit")
    if not streamlit:
        print("Error: streamlit not found. Install: pip install -r requirements.txt")
        return 1
    cmd = [
        streamlit,
        "run",
        str(STREAMLIT_APP),
        "--server.headless",
        "true",
        "--browser.gatherUsageStats",
        "false",
    ]
    return subprocess.call(cmd, cwd=str(SRC_DIR), env=os.environ.copy())


def main() -> int:
    global gateway_proc
    load_repo_dotenv()
    cfg = load_config()

    print("Intraday Trader — preflight")
    print(f"  Repo: {REPO_ROOT}")

    if not check_ollama():
        print("  Ollama: OFFLINE — start Ollama and run: ollama pull qwen3.5:4b")
    else:
        print("  Ollama: OK")

    if not check_dhan():
        print("  Dhan: MISSING — set DHAN_CLIENT_CODE and DHAN_TOKEN_ID in .env")
    elif not check_dhanhq_package():
        print("  Dhan SDK: MISSING — run: pip install -r requirements.txt")
    else:
        print("  Dhan: OK")

    if not os.environ.get("OLLAMA_API_KEY"):
        print("  Web search: no OLLAMA_API_KEY (will use watchlist fallback)")
    else:
        print("  Web search: OK")

    tg_ok, tg_note = check_telegram()
    print(f"  Telegram: {tg_note.upper() if tg_ok else tg_note}")

    gateway_proc = start_gateway()
    start_scheduler(cfg)

    def _shutdown(signum, frame):
        print("\nShutting down…")
        stop_scheduler()
        stop_gateway()
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    print("\nLaunching Streamlit UI…")
    try:
        return run_streamlit()
    finally:
        stop_scheduler()
        stop_gateway()


if __name__ == "__main__":
    raise SystemExit(main())
