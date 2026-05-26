#!/usr/bin/env python3
"""Intraday recommendation engine: Ollama search + LLM rank + Dhan quotes."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from config_loader import AppConfig, BASE_DIR, load_config, load_dotenv_repo
from dhan_client import DhanApiError, DhanClient, QuoteSnapshot
from ollama_research import (
    SearchSnippet,
    pick_candidates,
    rank_recommendations,
    web_search,
)
from trading_calendar import (
    format_date_iso,
    get_scan_target,
    market_session_ist,
)

IST = ZoneInfo("Asia/Kolkata")


@dataclass
class SkillEvent:
    skill: str
    action: str
    details: str


def log_event(events: list[SkillEvent], skill: str, action: str, details: str) -> None:
    events.append(SkillEvent(skill=skill, action=action, details=details))


def to_tool_trace(events: list[SkillEvent]) -> list[dict]:
    mapped: list[dict] = []
    for e in events:
        tool = "exec"
        if e.skill == "fs":
            tool = "read"
        elif e.skill == "agent-browser":
            tool = "web_fetch"
        elif e.skill == "ollama":
            tool = "gateway"
        mapped.append(
            {
                "source_skill": e.skill,
                "openclaw_tool": tool,
                "action": e.action,
                "details": e.details,
            }
        )
    return mapped


def quotes_table(quotes: list[QuoteSnapshot]) -> str:
    lines = ["symbol,ltp,open,high,low,change_pct,volume,price_mode"]
    for q in quotes:
        lines.append(
            f"{q.symbol},{q.ltp:.2f},{q.open:.2f},{q.high:.2f},{q.low:.2f},"
            f"{q.change_pct:.2f},{q.volume:.0f},{q.price_mode}"
        )
    return "\n".join(lines)


def _search_query_for_target(cfg: AppConfig, target_date_str: str, calendar_today_str: str, after_hours: bool) -> str:
    if target_date_str != calendar_today_str or after_hours:
        return cfg.search_query_template_next_session.format(date=target_date_str)
    return cfg.search_query_template.format(date=target_date_str)


def _quotes_unreliable(price_basis: str) -> bool:
    return price_basis in ("unavailable", "llm_estimated")


def apply_risk_guardrails(
    rec: dict[str, Any],
    quote: QuoteSnapshot | None,
    cfg: AppConfig,
    price_basis: str = "live",
    llm_only: bool = False,
) -> dict[str, Any] | None:
    symbol = str(rec.get("symbol", "")).upper().strip()
    if not symbol:
        return None
    side = str(rec.get("side", "BUY")).upper().strip()
    if side not in {"BUY", "SELL"}:
        side = "BUY"

    entry = float(rec.get("entry") or (quote.ltp if quote else 0))
    if entry <= 0 and quote:
        entry = quote.ltp or quote.close
    if entry <= 0:
        return None

    sl_pct = cfg.effective_sl_pct() / 100.0
    tp_pct = cfg.effective_tp_pct() / 100.0
    llm_sl = float(rec.get("sl") or 0)
    llm_tp = float(rec.get("tp") or 0)
    no_live_quotes = llm_only or _quotes_unreliable(price_basis)
    trust_llm_levels = no_live_quotes and llm_sl > 0 and llm_tp > 0

    if trust_llm_levels:
        sl, tp = llm_sl, llm_tp
        if side == "BUY" and (sl >= entry or tp <= entry):
            sl = entry * (1 - sl_pct)
            tp = entry * (1 + tp_pct)
        elif side == "SELL" and (sl <= entry or tp >= entry):
            sl = entry * (1 + sl_pct)
            tp = entry * (1 - tp_pct)
    else:
        use_day_range = quote and quote.price_mode != "reference_close" and quote.ltp > 0
        if side == "BUY":
            sl = entry * (1 - sl_pct)
            tp = entry * (1 + tp_pct)
            if use_day_range and quote.high > 0:
                tp = min(tp, quote.high * 1.002)
                sl = max(sl, quote.low * 0.998) if quote.low > 0 else sl
        else:
            sl = entry * (1 + sl_pct)
            tp = entry * (1 - tp_pct)
            if use_day_range and quote.low > 0:
                tp = max(tp, quote.low * 0.998)
                sl = min(sl, quote.high * 1.002) if quote.high > 0 else sl
        if llm_sl > 0:
            sl = llm_sl
        if llm_tp > 0:
            tp = llm_tp
        if side == "BUY" and (sl >= entry or tp <= entry):
            sl = entry * (1 - sl_pct)
            tp = entry * (1 + tp_pct)
        if side == "SELL" and (sl <= entry or tp >= entry):
            sl = entry * (1 + sl_pct)
            tp = entry * (1 - tp_pct)

    risk = abs(entry - sl)
    reward = abs(tp - entry)
    min_rr = 1.0 if no_live_quotes else cfg.min_risk_reward
    if risk <= 0 or reward / risk < min_rr:
        if no_live_quotes and risk > 0:
            if side == "BUY":
                tp = entry + risk * min_rr
                sl = entry - risk
            else:
                tp = entry - risk * min_rr
                sl = entry + risk
            reward = abs(tp - entry)
            risk = abs(entry - sl)
        if risk <= 0 or reward / risk < min_rr:
            return None

    confidence = rec.get("confidence", 0.5)
    try:
        confidence = max(0.0, min(1.0, float(confidence)))
    except (TypeError, ValueError):
        confidence = 0.5

    ltp = quote.ltp if quote and quote.ltp > 0 else entry
    rationale = str(rec.get("rationale", "")).strip() or "Intraday setup from momentum scan."
    if price_basis == "reference_close" and "last close" not in rationale.lower():
        rationale += " Prices use last close; refresh at market open."
    elif llm_only or price_basis == "llm_estimated":
        if "verify" not in rationale.lower() and "unavailable" not in rationale.lower():
            rationale += " Live quotes unavailable; levels from AI — verify at broker before trading."

    return {
        "symbol": symbol,
        "side": side,
        "confidence": round(confidence, 2),
        "entry": round(entry, 2),
        "ltp": round(ltp, 2),
        "tp": round(tp, 2),
        "sl": round(sl, 2),
        "rationale": rationale,
        "risk_reward": round(reward / risk, 2),
    }


def rule_based_fallback(
    quotes: list[QuoteSnapshot],
    top_n: int,
    cfg: AppConfig,
    price_basis: str,
) -> list[dict[str, Any]]:
    ranked = sorted(quotes, key=lambda q: abs(q.change_pct), reverse=True)
    out: list[dict[str, Any]] = []
    for q in ranked[:top_n]:
        if q.ltp <= 0:
            continue
        side = "BUY" if q.change_pct >= 0 else "SELL"
        rec = apply_risk_guardrails(
            {
                "symbol": q.symbol,
                "side": side,
                "confidence": 0.55,
                "entry": q.ltp,
                "rationale": f"Momentum {q.change_pct:+.2f}% from open.",
            },
            q,
            cfg,
            price_basis=price_basis,
        )
        if rec:
            out.append(rec)
    return out


def llm_only_fallback(
    raw_recs: list[dict[str, Any]],
    cfg: AppConfig,
    top_n: int,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rec in raw_recs:
        guarded = apply_risk_guardrails(
            rec,
            None,
            cfg,
            price_basis="llm_estimated",
            llm_only=True,
        )
        if guarded:
            out.append(guarded)
        if len(out) >= top_n:
            break
    return out


def watchlist_rank_backfill(
    model: str,
    cfg: AppConfig,
    final: list[dict[str, Any]],
    top_n: int,
    search_text: str,
    target_date_str: str,
    session_label: str,
    price_basis: str,
    events: list[SkillEvent],
) -> list[dict[str, Any]]:
    """Second LLM pass on liquid watchlist symbols when primary rank returned too few picks."""
    existing = {r["symbol"] for r in final}
    needed = top_n - len(final)
    if needed <= 0:
        return final

    pool = [s for s in cfg.watchlist_fallback if s not in existing][: max(needed * 2, 8)]
    if not pool:
        return final

    table = "symbol,ltp,note\n" + "\n".join(f"{s},0,no_live_quote" for s in pool)
    extra = rank_recommendations(
        model,
        cfg.ollama_model_fallback,
        table,
        search_text,
        needed,
        target_date=target_date_str,
        session_label=session_label,
        price_basis=price_basis if price_basis != "live" else "llm_estimated",
        use_thinking=cfg.use_thinking,
        num_ctx=min(cfg.context_tokens, 8192),
    )
    log_event(
        events,
        "ollama",
        "reason",
        f"Watchlist backfill returned {len(extra)} recommendations",
    )

    for rec in extra:
        if len(final) >= top_n:
            break
        sym = str(rec.get("symbol", "")).upper().strip()
        if not sym or sym in existing:
            continue
        guarded = apply_risk_guardrails(
            rec,
            None,
            cfg,
            price_basis="llm_estimated",
            llm_only=True,
        )
        if guarded:
            final.append(guarded)
            existing.add(sym)
    return final


def run_scan(
    output_dir: Path,
    config_path: Path | None = None,
    price_only: bool = False,
    prior_recommendations_path: Path | None = None,
) -> dict[str, Any]:
    load_dotenv_repo()
    cfg = load_config(config_path)
    events: list[SkillEvent] = []
    output_dir.mkdir(parents=True, exist_ok=True)

    target = get_scan_target()
    target_date_str = format_date_iso(target.trading_date)
    calendar_today_str = format_date_iso(target.calendar_today)

    model = cfg.effective_model()
    top_n = cfg.effective_top_n()
    dhan = DhanClient(
        exchange_segment=cfg.exchange_segment,
        instrument_type=cfg.instrument_type,
        scrip_cache_hours=cfg.scrip_cache_hours,
    )

    if not dhan.credentials_ok():
        raise RuntimeError("Dhan credentials missing. Set DHAN_CLIENT_CODE and DHAN_TOKEN_ID.")

    if price_only and prior_recommendations_path and prior_recommendations_path.exists():
        prior = json.loads(prior_recommendations_path.read_text(encoding="utf-8"))
        symbols = [r["symbol"] for r in prior.get("recommendations", []) if r.get("symbol")]
        resolved = dhan.resolve(symbols)
        quotes, price_basis = dhan.fetch_quotes_with_basis(
            resolved,
            use_reference_close=cfg.use_reference_close_after_hours,
        )
        log_event(events, "dhan", "fetch", f"Price refresh for {len(quotes)} symbols ({price_basis})")
        quote_map = {q.symbol: q for q in quotes}
        refreshed: list[dict[str, Any]] = []
        for rec in prior.get("recommendations", []):
            q = quote_map.get(rec["symbol"])
            if q:
                rec = dict(rec)
                rec["ltp"] = round(q.ltp, 2)
            refreshed.append(rec)
        payload = {
            "generated_at": datetime.now(IST).isoformat(),
            "market_session": market_session_ist(),
            "target_trading_date": prior.get("target_trading_date", target_date_str),
            "target_session_label": prior.get("target_session_label", target.session_label),
            "price_basis": price_basis,
            "search_note": prior.get("search_note", ""),
            "run_mode": "price_refresh",
            "model": model,
            "top_n": top_n,
            "recommendations": refreshed,
        }
        _write_artifacts(output_dir, payload, events, cfg)
        return payload

    if not cfg.allow_when_closed and target.is_after_hours:
        raise RuntimeError(
            "Market is closed and scan.allow_when_closed is false in config.yaml."
        )

    query = _search_query_for_target(
        cfg, target_date_str, calendar_today_str, target.is_after_hours
    )
    snippets, search_note = web_search(query, cfg.search_max_results)
    log_event(events, "agent-browser", "search", search_note)

    candidates = pick_candidates(
        model,
        cfg.ollama_model_fallback,
        snippets,
        cfg.watchlist_fallback,
        cfg.candidate_pool,
        target_date=target_date_str,
        session_label=target.session_label,
        use_thinking=cfg.use_thinking,
        num_ctx=min(cfg.context_tokens, 8192),
    )
    if not candidates:
        candidates = cfg.watchlist_fallback[: cfg.candidate_pool]
    log_event(events, "ollama", "reason", f"Candidate symbols: {', '.join(candidates[:12])}")

    resolved = dhan.resolve(candidates)
    if not resolved:
        resolved = dhan.resolve(cfg.watchlist_fallback[: cfg.candidate_pool])

    quotes: list[QuoteSnapshot] = []
    price_basis = "unavailable"
    dhan_note = ""
    try:
        quotes, price_basis = dhan.fetch_quotes_with_basis(
            resolved,
            use_reference_close=cfg.use_reference_close_after_hours,
        )
    except DhanApiError as exc:
        if not cfg.allow_llm_without_quotes:
            raise
        dhan_note = str(exc)
        log_event(events, "dhan", "fetch", f"Dhan unavailable: {dhan_note}")
        quotes = []

    if price_basis == "unavailable" and not dhan_note:
        try:
            dhan_note = dhan.quote_unavailable_reason() or ""
        except DhanApiError as exc:
            if not cfg.allow_llm_without_quotes:
                raise
            dhan_note = str(exc)

    log_event(
        events,
        "dhan",
        "fetch",
        (dhan_note or f"Fetched quotes for {len(quotes)} symbols (basis={price_basis})"),
    )

    search_text = "\n".join(f"{s.title}: {s.content[:300]}" for s in snippets)
    raw_recs = rank_recommendations(
        model,
        cfg.ollama_model_fallback,
        quotes_table(quotes),
        search_text,
        top_n,
        target_date=target_date_str,
        session_label=target.session_label,
        price_basis=price_basis,
        use_thinking=cfg.use_thinking,
        num_ctx=min(cfg.context_tokens, 8192),
    )
    log_event(events, "ollama", "reason", f"LLM returned {len(raw_recs)} recommendations")

    quote_map = {q.symbol: q for q in quotes}
    use_llm_guard = _quotes_unreliable(price_basis) or not any(q.ltp > 0 for q in quotes)
    final: list[dict[str, Any]] = []
    for rec in raw_recs:
        sym = str(rec.get("symbol", "")).upper().strip()
        if use_llm_guard:
            guarded = apply_risk_guardrails(
                rec, None, cfg, price_basis="llm_estimated", llm_only=True
            )
        else:
            guarded = apply_risk_guardrails(rec, quote_map.get(sym), cfg, price_basis=price_basis)
        if guarded:
            final.append(guarded)

    if len(final) < top_n:
        existing = {r["symbol"] for r in final}
        for rec in rule_based_fallback(quotes, top_n * 2, cfg, price_basis):
            if rec["symbol"] not in existing:
                final.append(rec)
            if len(final) >= top_n:
                break

    if len(final) < top_n and cfg.allow_llm_without_quotes:
        existing = {r["symbol"] for r in final}
        for rec in llm_only_fallback(raw_recs, cfg, top_n):
            if rec["symbol"] not in existing:
                final.append(rec)
            if len(final) >= top_n:
                break
        if final and price_basis == "unavailable":
            price_basis = "llm_estimated"

    if len(final) < top_n and cfg.allow_llm_without_quotes:
        final = watchlist_rank_backfill(
            model,
            cfg,
            final,
            top_n,
            search_text,
            target_date_str,
            target.session_label,
            price_basis,
            events,
        )
        if final and price_basis == "unavailable":
            price_basis = "llm_estimated"

    final = final[:top_n]
    partial_note = ""
    if 0 < len(final) < top_n:
        partial_note = f" Only {len(final)}/{top_n} picks passed filters."

    if not final:
        priced = sum(1 for q in quotes if q.ltp > 0)
        msg = (
            f"No recommendations produced (LLM returned {len(raw_recs)}, "
            f"quotes with LTP: {priced}/{len(quotes)})."
        )
        if dhan_note:
            msg += f" Dhan: {dhan_note}"
        else:
            msg += (
                " Refresh DHAN_TOKEN_ID in .env if expired, ensure Ollama models are pulled, "
                "and check that symbols resolve in the scrip master."
            )
        raise RuntimeError(msg)

    payload = {
        "generated_at": datetime.now(IST).isoformat(),
        "market_session": target.market_session,
        "target_trading_date": target_date_str,
        "target_session_label": target.session_label,
        "calendar_today": calendar_today_str,
        "price_basis": price_basis,
        "search_note": search_note
        + (f" | {dhan_note}" if dhan_note else "")
        + partial_note,
        "search_query": query,
        "run_mode": "full_scan",
        "model": model,
        "top_n": top_n,
        "candidates_scanned": [q.symbol for q in quotes if q.ltp > 0],
        "recommendations": final,
    }
    _write_artifacts(output_dir, payload, events, cfg)
    return payload


def _write_artifacts(
    output_dir: Path,
    payload: dict[str, Any],
    events: list[SkillEvent],
    cfg: AppConfig,
) -> None:
    rec_path = output_dir / "recommendations.json"
    rec_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    log_event(events, "fs", "write", f"Wrote {rec_path.name}")

    trace = to_tool_trace(events)
    (output_dir / "tool_trace.json").write_text(json.dumps(trace, indent=2), encoding="utf-8")

    lines = [
        "# Intraday Trading Report",
        "",
        f"- Generated: {payload.get('generated_at')}",
        f"- Target session: {payload.get('target_session_label')} ({payload.get('target_trading_date')})",
        f"- Market now: {payload.get('market_session')}",
        f"- Price basis: {payload.get('price_basis')}",
        f"- Model: {payload.get('model')}",
        f"- Search: {payload.get('search_note', '')}",
        "",
        "## Recommendations",
        "",
    ]
    for i, rec in enumerate(payload.get("recommendations", []), 1):
        lines.extend(
            [
                f"### {i}. {rec.get('symbol')} — {rec.get('side')}",
                f"- LTP: {rec.get('ltp')} | Entry: {rec.get('entry')}",
                f"- TP: {rec.get('tp')} | SL: {rec.get('sl')} | R:R {rec.get('risk_reward', 'n/a')}",
                f"- Confidence: {rec.get('confidence')}",
                f"- {rec.get('rationale')}",
                "",
            ]
        )
    lines.append("## Disclaimer")
    lines.append("Not financial advice. For paper trading and education only.")
    (output_dir / "intraday_report.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Intraday stock recommendation engine")
    parser.add_argument(
        "--config",
        default=str(BASE_DIR / "config.yaml"),
        help="Path to config.yaml",
    )
    parser.add_argument(
        "--output-dir",
        default=str(BASE_DIR / "output"),
        help="Directory for recommendations.json and reports",
    )
    parser.add_argument(
        "--price-only",
        action="store_true",
        help="Refresh LTP only using prior recommendations.json in output dir",
    )
    args = parser.parse_args()
    output_dir = Path(args.output_dir)
    prior = output_dir / "recommendations.json"
    run_scan(
        output_dir=output_dir,
        config_path=Path(args.config),
        price_only=args.price_only,
        prior_recommendations_path=prior if prior.exists() else None,
    )
    print(f"Wrote recommendations to {output_dir / 'recommendations.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
