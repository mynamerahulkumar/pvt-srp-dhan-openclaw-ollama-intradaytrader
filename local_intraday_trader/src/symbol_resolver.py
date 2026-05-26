#!/usr/bin/env python3
"""Resolve NSE trading symbols to Dhan security IDs via scrip master CSV."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from config_loader import BASE_DIR
from dhan_bootstrap import import_security

CACHE_DIR = BASE_DIR / "cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
SCRIP_CACHE = CACHE_DIR / "scrip_master.csv"


@dataclass(frozen=True)
class ResolvedSymbol:
    symbol: str
    security_id: str
    exchange_segment: str


def _pick_column(df: pd.DataFrame, candidates: list[str]) -> str | None:
    lower_map = {c.lower(): c for c in df.columns}
    for name in candidates:
        if name.lower() in lower_map:
            return lower_map[name.lower()]
    return None


def _load_scrip_df(cache_hours: int) -> pd.DataFrame:
    if SCRIP_CACHE.exists():
        age_hours = (time.time() - SCRIP_CACHE.stat().st_mtime) / 3600.0
        if age_hours <= cache_hours:
            return pd.read_csv(SCRIP_CACHE, low_memory=False)

    Security = import_security()
    df = Security.fetch_security_list("compact", filename=str(SCRIP_CACHE))
    if df is None or df.empty:
        if SCRIP_CACHE.exists():
            return pd.read_csv(SCRIP_CACHE, low_memory=False)
        raise RuntimeError("Failed to download Dhan scrip master CSV.")
    return df


def build_symbol_index(
    exchange_segment: str = "NSE_EQ",
    instrument_type: str = "EQUITY",
    cache_hours: int = 24,
) -> dict[str, ResolvedSymbol]:
    df = _load_scrip_df(cache_hours)

    sym_col = _pick_column(
        df,
        [
            "SEM_TRADING_SYMBOL",
            "TRADING_SYMBOL",
            "SYMBOL_NAME",
            "SYMBOL",
        ],
    )
    id_col = _pick_column(
        df,
        ["SEM_SMST_SECURITY_ID", "SECURITY_ID", "SEM_SECURITY_ID"],
    )
    exch_col = _pick_column(df, ["SEM_EXM_EXCH_ID", "EXCH_ID", "EXCHANGE"])
    seg_col = _pick_column(df, ["SEM_SEGMENT", "SEGMENT", "INSTRUMENT"])
    inst_col = _pick_column(df, ["SEM_INSTRUMENT_NAME", "INSTRUMENT", "INSTRUMENT_TYPE"])

    if not sym_col or not id_col:
        raise RuntimeError(
            f"Scrip master missing symbol/security columns. Found: {list(df.columns)[:12]}"
        )

    filtered = df.copy()
    if exch_col:
        filtered = filtered[
            filtered[exch_col].astype(str).str.upper().isin({"NSE", "NSE_EQ"})
        ]
    if seg_col:
        filtered = filtered[
            filtered[seg_col].astype(str).str.upper().str.contains("E", na=False)
        ]
    if inst_col:
        filtered = filtered[
            filtered[inst_col]
            .astype(str)
            .str.upper()
            .str.contains(instrument_type.upper()[:3], na=False)
        ]

    index: dict[str, ResolvedSymbol] = {}
    for _, row in filtered.iterrows():
        symbol = str(row[sym_col]).strip().upper()
        if not symbol or symbol in index:
            continue
        security_id = str(int(float(row[id_col]))) if pd.notna(row[id_col]) else ""
        if not security_id:
            continue
        index[symbol] = ResolvedSymbol(
            symbol=symbol,
            security_id=security_id,
            exchange_segment=exchange_segment,
        )
    return index


def resolve_symbols(
    symbols: list[str],
    exchange_segment: str = "NSE_EQ",
    instrument_type: str = "EQUITY",
    cache_hours: int = 24,
) -> list[ResolvedSymbol]:
    index = build_symbol_index(exchange_segment, instrument_type, cache_hours)
    resolved: list[ResolvedSymbol] = []
    for raw in symbols:
        sym = raw.strip().upper()
        if sym in index:
            resolved.append(index[sym])
    return resolved
