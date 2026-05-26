#!/usr/bin/env python3
"""Dhan API client for live quotes and OHLC."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from dhan_bootstrap import import_dhanhq
from symbol_resolver import ResolvedSymbol, resolve_symbols


class DhanApiError(RuntimeError):
    """Raised when Dhan API returns an authentication or permission error."""


@dataclass
class QuoteSnapshot:
    symbol: str
    security_id: str
    ltp: float
    open: float
    high: float
    low: float
    close: float
    volume: float
    change_pct: float
    price_mode: str = "live"


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _api_error_message(response: dict[str, Any]) -> str | None:
    remarks = response.get("remarks")
    if isinstance(remarks, dict):
        code = remarks.get("error_code") or remarks.get("error_type")
        msg = remarks.get("error_message") or remarks.get("message")
        if code or msg:
            return f"{code}: {msg}" if code and msg else str(code or msg)
    if isinstance(remarks, str) and remarks.strip():
        return remarks.strip()
    return None


def _raise_on_fatal_dhan_error(response: dict[str, Any]) -> None:
    """Raise only for invalid/expired token (DH-901). Data subscription gaps (DH-902) are non-fatal."""
    err = _api_error_message(response) or ""
    lower = err.lower()
    if (
        "invalid_authentication" in lower
        or "dh-901" in lower
        or "invalid or expired" in lower
    ):
        raise DhanApiError(
            "Dhan access token is invalid or expired. "
            "Generate a new token in the Dhan portal (API → Access Token) and update "
            "DHAN_TOKEN_ID in your .env file."
        )


def data_api_unavailable_message(response: dict[str, Any]) -> str | None:
    err = _api_error_message(response) or ""
    lower = err.lower()
    if "dh-902" in lower or "not subscribed" in lower or "data apis" in lower:
        return (
            "Dhan Data API is not enabled on this account (subscribe in Dhan portal). "
            "Using AI-estimated prices until live quotes are available."
        )
    return None


def _extract_segment_map(response: dict[str, Any], segment: str) -> dict[str, dict[str, Any]]:
    data = response.get("data") or {}
    if isinstance(data, dict):
        if segment in data and isinstance(data[segment], dict):
            return {str(k): v for k, v in data[segment].items() if isinstance(v, dict)}
        inner = data.get("data")
        if isinstance(inner, dict) and segment in inner:
            seg = inner[segment]
            if isinstance(seg, dict):
                return {str(k): v for k, v in seg.items() if isinstance(v, dict)}
        if all(isinstance(v, dict) for v in data.values()):
            merged: dict[str, dict[str, Any]] = {}
            for val in data.values():
                if isinstance(val, dict):
                    merged.update({str(k): v for k, v in val.items() if isinstance(v, dict)})
            return merged
    return {}


def _parse_quote_row(symbol: str, security_id: str, row: dict[str, Any]) -> QuoteSnapshot:
    ohlc = row.get("ohlc") if isinstance(row.get("ohlc"), dict) else {}
    ltp = _as_float(
        row.get("last_price")
        or row.get("ltp")
        or row.get("LTP")
        or ohlc.get("close")
    )
    open_px = _as_float(ohlc.get("open") or row.get("open"))
    high_px = _as_float(ohlc.get("high") or row.get("high"))
    low_px = _as_float(ohlc.get("low") or row.get("low"))
    close_px = _as_float(ohlc.get("close") or row.get("close") or ltp)
    volume = _as_float(row.get("volume") or row.get("traded_volume"))
    if open_px <= 0:
        open_px = close_px or ltp
    change_pct = ((ltp - open_px) / open_px * 100.0) if open_px else 0.0
    return QuoteSnapshot(
        symbol=symbol,
        security_id=security_id,
        ltp=ltp,
        open=open_px,
        high=high_px,
        low=low_px,
        close=close_px,
        volume=volume,
        change_pct=change_pct,
    )


def _last_historical_ohlc(data: Any) -> tuple[float, float, float, float, float] | None:
    """Return (open, high, low, close, volume) from last candle in historical response."""
    if not isinstance(data, dict):
        return None
    closes = data.get("close")
    if isinstance(closes, list) and closes:
        idx = -1
        o = _as_float((data.get("open") or [0])[idx] if isinstance(data.get("open"), list) else 0)
        h = _as_float((data.get("high") or [0])[idx] if isinstance(data.get("high"), list) else 0)
        lo = _as_float((data.get("low") or [0])[idx] if isinstance(data.get("low"), list) else 0)
        c = _as_float(closes[idx])
        vol = _as_float((data.get("volume") or [0])[idx] if isinstance(data.get("volume"), list) else 0)
        if c > 0:
            return o, h, lo, c, vol
    if isinstance(data.get("data"), list) and data["data"]:
        row = data["data"][-1]
        if isinstance(row, dict):
            c = _as_float(row.get("close") or row.get("Close"))
            if c > 0:
                return (
                    _as_float(row.get("open") or row.get("Open")),
                    _as_float(row.get("high") or row.get("High")),
                    _as_float(row.get("low") or row.get("Low")),
                    c,
                    _as_float(row.get("volume") or row.get("Volume")),
                )
    return None


class DhanClient:
    def __init__(
        self,
        client_id: str | None = None,
        access_token: str | None = None,
        exchange_segment: str = "NSE_EQ",
        instrument_type: str = "EQUITY",
        scrip_cache_hours: int = 24,
    ) -> None:
        self.client_id = (client_id or os.environ.get("DHAN_CLIENT_CODE", "")).strip()
        self.access_token = (access_token or os.environ.get("DHAN_TOKEN_ID", "")).strip()
        self.exchange_segment = exchange_segment
        self.instrument_type = instrument_type
        self.scrip_cache_hours = scrip_cache_hours
        self._dhan = None
        self._auth_checked = False

    def credentials_ok(self) -> bool:
        return bool(self.client_id and self.access_token)

    def _client(self):
        if self._dhan is not None:
            return self._dhan
        if not self.credentials_ok():
            raise RuntimeError(
                "Dhan credentials missing. Set DHAN_CLIENT_CODE and DHAN_TOKEN_ID in .env"
            )
        DhanContext, dhanhq_cls = import_dhanhq()
        ctx = DhanContext(self.client_id, self.access_token)
        self._dhan = dhanhq_cls(ctx)
        return self._dhan

    def verify_api_access(self, probe_security_id: str = "2885") -> None:
        """Fail fast with a clear message if the Dhan token is invalid."""
        if self._auth_checked:
            return
        client = self._client()
        to_date = date.today()
        from_date = to_date - timedelta(days=10)
        response = client.historical_daily_data(
            probe_security_id,
            self.exchange_segment,
            self.instrument_type,
            from_date.isoformat(),
            to_date.isoformat(),
        )
        _raise_on_fatal_dhan_error(response)
        self._auth_checked = True

    def quote_unavailable_reason(self, probe_security_id: str = "2885") -> str | None:
        """Human-readable hint when live/historical quotes cannot be loaded."""
        client = self._client()
        to_date = date.today()
        from_date = to_date - timedelta(days=5)
        response = client.historical_daily_data(
            probe_security_id,
            self.exchange_segment,
            self.instrument_type,
            from_date.isoformat(),
            to_date.isoformat(),
        )
        _raise_on_fatal_dhan_error(response)
        return data_api_unavailable_message(response)

    def resolve(self, symbols: list[str]) -> list[ResolvedSymbol]:
        return resolve_symbols(
            symbols,
            exchange_segment=self.exchange_segment,
            instrument_type=self.instrument_type,
            cache_hours=self.scrip_cache_hours,
        )

    def _market_feed_payload(self, resolved: list[ResolvedSymbol]) -> dict[str, list[int]]:
        ids: list[int] = []
        for item in resolved:
            try:
                ids.append(int(item.security_id))
            except (TypeError, ValueError):
                continue
        return {self.exchange_segment: ids}

    def _fetch_market_feed(self, resolved: list[ResolvedSymbol]) -> dict[str, dict[str, Any]]:
        client = self._client()
        payload = self._market_feed_payload(resolved)
        if not payload.get(self.exchange_segment):
            return {}

        last_response: dict[str, Any] = {}
        for fetcher_name in ("ohlc_data", "ticker_data", "quote_data"):
            fetcher = getattr(client, fetcher_name, None)
            if not callable(fetcher):
                continue
            response = fetcher(payload)
            last_response = response if isinstance(response, dict) else {}
            _raise_on_fatal_dhan_error(last_response)
            segment_map = _extract_segment_map(last_response, self.exchange_segment)
            if segment_map:
                return segment_map
        return {}

    def _fetch_historical_snapshots(self, resolved: list[ResolvedSymbol]) -> list[QuoteSnapshot]:
        client = self._client()
        to_date = date.today()
        from_date = to_date - timedelta(days=14)
        snapshots: list[QuoteSnapshot] = []
        for item in resolved:
            response = client.historical_daily_data(
                item.security_id,
                self.exchange_segment,
                self.instrument_type,
                from_date.isoformat(),
                to_date.isoformat(),
            )
            _raise_on_fatal_dhan_error(response)
            if str(response.get("status", "")).lower() != "success":
                continue
            ohlc = _last_historical_ohlc(response.get("data"))
            if not ohlc:
                continue
            open_px, high_px, low_px, close_px, volume = ohlc
            change_pct = ((close_px - open_px) / open_px * 100.0) if open_px else 0.0
            snapshots.append(
                QuoteSnapshot(
                    symbol=item.symbol,
                    security_id=item.security_id,
                    ltp=close_px,
                    open=open_px,
                    high=high_px,
                    low=low_px,
                    close=close_px,
                    volume=volume,
                    change_pct=change_pct,
                    price_mode="reference_close",
                )
            )
        return snapshots

    def _apply_reference_close(
        self, snapshots: list[QuoteSnapshot], use_reference: bool
    ) -> None:
        if not use_reference:
            return
        for snap in snapshots:
            if snap.ltp <= 0 and snap.close > 0:
                snap.ltp = snap.close
                snap.price_mode = "reference_close"
            elif snap.ltp <= 0 and snap.high > 0:
                snap.ltp = snap.high
                snap.price_mode = "reference_close"

    def _empty_snapshots(self, resolved: list[ResolvedSymbol]) -> list[QuoteSnapshot]:
        return [
            QuoteSnapshot(
                symbol=item.symbol,
                security_id=item.security_id,
                ltp=0.0,
                open=0.0,
                high=0.0,
                low=0.0,
                close=0.0,
                volume=0.0,
                change_pct=0.0,
                price_mode="unavailable",
            )
            for item in resolved
        ]

    def fetch_quotes(
        self,
        resolved: list[ResolvedSymbol],
        use_reference_close: bool = True,
    ) -> list[QuoteSnapshot]:
        if not resolved:
            return []

        self.verify_api_access(resolved[0].security_id)
        id_to_symbol = {r.security_id: r.symbol for r in resolved}
        segment_map = self._fetch_market_feed(resolved)
        snapshots: list[QuoteSnapshot] = []
        for sec_id, row in segment_map.items():
            symbol = id_to_symbol.get(str(sec_id), id_to_symbol.get(sec_id, str(sec_id)))
            snapshots.append(_parse_quote_row(symbol, str(sec_id), row))

        if not snapshots or not any(s.ltp > 0 or s.close > 0 for s in snapshots):
            historical = self._fetch_historical_snapshots(resolved)
            if historical:
                snapshots = historical
            elif not snapshots:
                snapshots = self._empty_snapshots(resolved)

        seen = {s.symbol for s in snapshots}
        for item in resolved:
            if item.symbol not in seen:
                snapshots.append(
                    QuoteSnapshot(
                        symbol=item.symbol,
                        security_id=item.security_id,
                        ltp=0.0,
                        open=0.0,
                        high=0.0,
                        close=0.0,
                        volume=0.0,
                        change_pct=0.0,
                        price_mode="unavailable",
                    )
                )

        self._apply_reference_close(snapshots, use_reference_close)
        return snapshots

    def fetch_quotes_with_basis(
        self,
        resolved: list[ResolvedSymbol],
        use_reference_close: bool = True,
    ) -> tuple[list[QuoteSnapshot], str]:
        quotes = self.fetch_quotes(resolved, use_reference_close=use_reference_close)
        modes = {q.price_mode for q in quotes if q.ltp > 0}
        if "reference_close" in modes and "live" in modes:
            return quotes, "mixed"
        if "reference_close" in modes:
            return quotes, "reference_close"
        if any(q.ltp > 0 for q in quotes):
            return quotes, "live"
        return quotes, "unavailable"

    def refresh_ltps(self, snapshots: list[QuoteSnapshot]) -> list[QuoteSnapshot]:
        symbols = [s.symbol for s in snapshots]
        resolved = self.resolve(symbols)
        fresh = self.fetch_quotes(resolved)
        fresh_map = {q.symbol: q for q in fresh}
        updated: list[QuoteSnapshot] = []
        for snap in snapshots:
            updated.append(fresh_map.get(snap.symbol, snap))
        return updated
