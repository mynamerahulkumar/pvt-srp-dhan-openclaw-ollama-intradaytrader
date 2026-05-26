#!/usr/bin/env python3
"""Ensure dhanhq is importable (PyPI package or optional vendored copy)."""

from __future__ import annotations

import sys
from pathlib import Path

from config_loader import REPO_ROOT

_VENDORED = REPO_ROOT / "bkp_dhan" / "DhanHQ-py-main" / "src"
_bootstrapped = False


def ensure_dhanhq_path() -> None:
    global _bootstrapped
    if _bootstrapped:
        return
    if _VENDORED.is_dir() and str(_VENDORED) not in sys.path:
        sys.path.insert(0, str(_VENDORED))
    _bootstrapped = True


def import_dhanhq():
    """Return (DhanContext, dhanhq class). Raises RuntimeError with install hint if missing."""
    ensure_dhanhq_path()
    try:
        from dhanhq import DhanContext, dhanhq

        return DhanContext, dhanhq
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "Python package 'dhanhq' is not installed. From the repo root run:\n"
            "  source .venv/bin/activate\n"
            "  pip install -r requirements.txt"
        ) from exc


def import_security():
    ensure_dhanhq_path()
    try:
        from dhanhq import Security

        return Security
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "Python package 'dhanhq' is not installed. From the repo root run:\n"
            "  pip install -r requirements.txt"
        ) from exc
