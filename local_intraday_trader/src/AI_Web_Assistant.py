#!/usr/bin/env python3
"""Runtime helpers for the Intraday Trader Streamlit UI."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request

from config_loader import BASE_DIR, REPO_ROOT, load_config
from runtime_env import OPENCLAW_CONFIG, OPENCLAW_STATE, load_repo_dotenv, openclaw_env

RUNS_DIR = BASE_DIR / "web_runs"
RUNS_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_PATH = BASE_DIR / "config.yaml"


@dataclass(slots=True)
class ScanRunResult:
    run_id: str
    run_root: Path
    output_dir: Path
    recommendations_path: Path
    report_path: Path
    trace_path: Path
    run_mode: str
    status_note: str
    recommendations: dict
    trace_preview: str
    stdout: str
    stderr: str


def gateway_start_instructions() -> str:
    repo_root = shlex.quote(str(REPO_ROOT))
    config_path = shlex.quote(str(OPENCLAW_CONFIG))
    state_path = shlex.quote(str(OPENCLAW_STATE))
    return (
        f"cd {repo_root}\n"
        f'export OPENCLAW_CONFIG_PATH={config_path}\n'
        f'export OPENCLAW_STATE_DIR={state_path}\n'
        "openclaw gateway --force"
    )


def probe_gateway_http(gateway_url: str) -> tuple[bool, str]:
    if not gateway_url:
        return False, "No gateway URL configured."
    base = gateway_url.rstrip("/")
    for path in ("", "/health", "/api/health"):
        url = f"{base}{path}"
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=4) as resp:
                if resp.status < 500:
                    return True, f"Reachable at {base} (HTTP {resp.status})"
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                return True, f"Reachable at {base} (HTTP {exc.code})"
        except Exception:
            continue
    return False, f"Could not reach {base}"


def openclaw_status(cfg=None) -> tuple[str, str]:
    """Return (label, detail) for UI: Direct mode | Connected | Not connected."""
    cfg = cfg or load_config(CONFIG_PATH)
    prefer_direct = cfg.prefer_direct_scan or os.environ.get(
        "PREFER_DIRECT_SCAN", ""
    ).lower() in {"1", "true", "yes"}
    if prefer_direct:
        return (
            "Direct mode",
            "Scans use local Python (openclaw.prefer_direct_scan: true).",
        )
    ready, detail = ensure_openclaw_ready(cfg)
    if ready:
        return "Connected", detail
    return "Not connected", detail


def ensure_openclaw_ready(cfg=None) -> tuple[bool, str]:
    cfg = cfg or load_config(CONFIG_PATH)
    if cfg.prefer_direct_scan or os.environ.get("PREFER_DIRECT_SCAN", "").lower() in {
        "1",
        "true",
        "yes",
    }:
        return False, "Direct mode (openclaw.prefer_direct_scan: true in config.yaml)."

    env = openclaw_env(cfg.openclaw_gateway_url)
    try:
        proc = subprocess.run(
            ["openclaw", "health"],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
            env=env,
            timeout=15,
        )
        if proc.returncode == 0:
            return True, "OpenClaw gateway is healthy (openclaw health)."
        cli_reason = (proc.stdout or proc.stderr or "OpenClaw health check failed.").strip()
    except FileNotFoundError:
        cli_reason = "OpenClaw CLI not found on PATH."
    except Exception as exc:
        cli_reason = str(exc)

    if cfg.openclaw_gateway_url:
        http_ok, http_msg = probe_gateway_http(cfg.openclaw_gateway_url)
        if http_ok:
            return (
                True,
                f"{http_msg}. CLI health failed: {cli_reason} "
                "— set OPENCLAW_GATEWAY_TOKEN to match your running gateway.",
            )

    return False, cli_reason


def build_main_command(
    output_dir: Path,
    config_path: Path,
    price_only: bool = False,
) -> list[str]:
    args = [
        sys.executable,
        str(BASE_DIR / "src" / "intraday_engine.py"),
        "--config",
        str(config_path),
        "--output-dir",
        str(output_dir),
    ]
    if price_only:
        args.append("--price-only")
    return args


def build_slash_command(
    output_dir: Path,
    config_path: Path,
    price_only: bool = False,
) -> str:
    cmd = build_main_command(output_dir, config_path, price_only)
    raw = " ".join(shlex.quote(a) for a in cmd)
    return f"/local-intraday-trader {raw}"


def wait_for_outputs(output_dir: Path, timeout_sec: int = 180) -> bool:
    required = [
        output_dir / "recommendations.json",
        output_dir / "intraday_report.md",
        output_dir / "tool_trace.json",
    ]
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if all(path.exists() for path in required):
            return True
        time.sleep(1.0)
    return False


def next_run_id() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"


def prepare_run_directories(run_id: str | None = None) -> tuple[str, Path, Path]:
    resolved_run_id = run_id or next_run_id()
    run_root = RUNS_DIR / resolved_run_id
    output_dir = run_root / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    return resolved_run_id, run_root, output_dir


def latest_recommendations_path() -> Path | None:
    if not RUNS_DIR.exists():
        return None
    candidates = sorted(
        RUNS_DIR.glob("*/output/recommendations.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def load_recommendations(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _format_scan_failure(
    prefer_direct: bool,
    reason: str,
    direct_proc: subprocess.CompletedProcess[str],
) -> str:
    engine_out = ((direct_proc.stdout or "") + "\n" + (direct_proc.stderr or "")).strip()
    if prefer_direct:
        return (
            "Intraday scan failed (direct mode — OpenClaw skipped by config).\n\n"
            f"{engine_out}\n\n"
            "OpenClaw is not required in direct mode. Common fixes:\n"
            "- Refresh DHAN_TOKEN_ID or enable Dhan Data APIs for live prices\n"
            "- Run: ollama pull qwen3.5:4b\n\n"
            "To route scans through OpenClaw instead, set "
            "openclaw.prefer_direct_scan: false in config.yaml and align "
            "OPENCLAW_GATEWAY_TOKEN with your gateway UI (#token=…)."
        ).strip()
    return (
        "Intraday scan failed.\n\n"
        f"{engine_out}\n\n"
        "To restore OpenClaw mode, start the gateway:\n"
        f"{gateway_start_instructions()}\n\n"
        f"OpenClaw details: {reason}"
    ).strip()


def execute_scan(
    output_dir: Path,
    price_only: bool = False,
    run_id: str | None = None,
) -> ScanRunResult:
    resolved_id = run_id or next_run_id()
    run_root = RUNS_DIR / resolved_id
    run_root.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    if price_only:
        prior = latest_recommendations_path()
        if prior and prior.exists():
            dest = output_dir / "recommendations.json"
            dest.write_text(prior.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            raise RuntimeError("No prior recommendations found. Run a full scan first.")

    main_cmd = build_main_command(output_dir, CONFIG_PATH, price_only)
    cfg = load_config(CONFIG_PATH)
    prefer_direct = cfg.prefer_direct_scan or os.environ.get(
        "PREFER_DIRECT_SCAN", ""
    ).lower() in {"1", "true", "yes"}
    ready, reason = (
        (False, "Direct mode (openclaw.prefer_direct_scan: true in config.yaml).")
        if prefer_direct
        else ensure_openclaw_ready(cfg)
    )
    run_mode = "direct"
    status_note = "Ran in direct mode (OpenClaw skipped by config)." if prefer_direct else (
        "Ran directly via local Python runner."
    )
    proc: subprocess.CompletedProcess[str] | None = None
    scan_timeout = 600 if not price_only else 30

    if ready:
        slash_message = build_slash_command(output_dir, CONFIG_PATH, price_only)
        agent_cmd = [
            "openclaw",
            "agent",
            "--local",
            "--session-id",
            f"intraday-{resolved_id}",
            "--message",
            slash_message,
            "--timeout",
            "300",
        ]
        proc = subprocess.run(
            agent_cmd,
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
            env=openclaw_env(cfg.openclaw_gateway_url),
        )
        if wait_for_outputs(output_dir, timeout_sec=180):
            run_mode = "openclaw"
            status_note = "Ran via OpenClaw agent execution."
        else:
            ready = False
            reason = (
                "OpenClaw run did not produce expected outputs.\n\n"
                + ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            ).strip()

    if not ready:
        load_repo_dotenv()
        direct_env = openclaw_env(cfg.openclaw_gateway_url)
        direct_proc = subprocess.run(
            main_cmd,
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
            env=direct_env,
            timeout=scan_timeout,
        )
        proc = direct_proc
        if direct_proc.returncode != 0 or not wait_for_outputs(
            output_dir, timeout_sec=scan_timeout
        ):
            raise RuntimeError(
                _format_scan_failure(prefer_direct, reason, direct_proc)
            )
        if prefer_direct:
            status_note = "Ran in direct mode (OpenClaw skipped by config)."
        else:
            status_note = (
                "OpenClaw was unavailable; ran directly via local Python.\n\n"
                f"OpenClaw details: {reason}"
            )

    rec_path = output_dir / "recommendations.json"
    report_path = output_dir / "intraday_report.md"
    trace_path = output_dir / "tool_trace.json"
    recommendations = load_recommendations(rec_path)
    trace_preview = trace_path.read_text(encoding="utf-8", errors="ignore")[:2000]

    return ScanRunResult(
        run_id=resolved_id,
        run_root=run_root,
        output_dir=output_dir,
        recommendations_path=rec_path,
        report_path=report_path,
        trace_path=trace_path,
        run_mode=run_mode,
        status_note=status_note,
        recommendations=recommendations,
        trace_preview=trace_preview,
        stdout=proc.stdout if proc else "",
        stderr=proc.stderr if proc else "",
    )


def run_intraday_scan(price_only: bool = False) -> ScanRunResult:
    run_id, run_root, output_dir = prepare_run_directories()
    return execute_scan(output_dir=output_dir, price_only=price_only, run_id=run_id)
