#!/usr/bin/env python3
"""Ollama web search and local LLM helpers."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib import error, request
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"


@dataclass
class SearchSnippet:
    title: str
    url: str
    content: str


def ist_today_str() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


def web_search(query: str, max_results: int = 8) -> tuple[list[SearchSnippet], str]:
    """Run Ollama cloud web search. Returns snippets and status note."""
    api_key = os.environ.get("OLLAMA_API_KEY", "").strip()
    if not api_key:
        return [], "OLLAMA_API_KEY not set; using watchlist fallback only."

    payload = json.dumps({"query": query, "max_results": max_results}).encode("utf-8")
    req = request.Request(
        "https://ollama.com/api/web_search",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return [], f"Web search failed: {exc}"

    snippets: list[SearchSnippet] = []
    for item in body.get("results") or []:
        if not isinstance(item, dict):
            continue
        snippets.append(
            SearchSnippet(
                title=str(item.get("title", "")),
                url=str(item.get("url", "")),
                content=str(item.get("content", ""))[:1200],
            )
        )
    return snippets, f"Fetched {len(snippets)} web search results."


def _extract_message_text(message: dict[str, Any]) -> str:
    content = str(message.get("content", "")).strip()
    if content:
        return content
    thinking = str(message.get("thinking", "")).strip()
    if thinking:
        # Last resort: try to find JSON in thinking trace
        start = thinking.rfind("{")
        end = thinking.rfind("}")
        if start >= 0 and end > start:
            return thinking[start : end + 1]
    return ""


def _ollama_chat_http(
    model: str,
    messages: list[dict[str, str]],
    timeout: int = 180,
    use_thinking: bool = False,
    num_ctx: int = 8192,
) -> str:
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": use_thinking,
        "options": {"num_ctx": num_ctx},
    }
    data = json.dumps(payload).encode("utf-8")
    req = request.Request(
        OLLAMA_CHAT_URL,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:500]
        raise RuntimeError(f"Ollama HTTP {exc.code} for {model}: {detail}") from exc
    except error.URLError as exc:
        raise RuntimeError(
            f"Cannot reach Ollama at {OLLAMA_CHAT_URL}. Is `ollama serve` running?"
        ) from exc

    if body.get("error"):
        raise RuntimeError(f"Ollama error for {model}: {body['error']}")

    message = body.get("message") or {}
    text = _extract_message_text(message)
    if not text:
        raise RuntimeError(
            f"Ollama returned empty content for {model}. "
            "Try `ollama pull {model}` or set ollama.use_thinking: false in config.yaml."
        )
    return text


def ollama_chat(
    model: str,
    messages: list[dict[str, str]],
    fallback_model: str,
    use_thinking: bool = False,
    num_ctx: int = 8192,
) -> str:
    errors: list[str] = []
    for candidate in (model, fallback_model):
        if not candidate:
            continue
        try:
            return _ollama_chat_http(
                candidate,
                messages,
                use_thinking=use_thinking,
                num_ctx=num_ctx,
            )
        except Exception as exc:
            errors.append(f"{candidate}: {exc}")
            continue
    detail = "; ".join(errors) if errors else "no models configured"
    raise RuntimeError(
        f"Ollama chat failed for {model}, {fallback_model}. Details: {detail}"
    )


def extract_json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]
    return json.loads(text)


def pick_candidates(
    model: str,
    fallback_model: str,
    snippets: list[SearchSnippet],
    watchlist: list[str],
    candidate_pool: int,
    target_date: str,
    session_label: str,
    use_thinking: bool = False,
    num_ctx: int = 8192,
) -> list[str]:
    search_text = "\n\n".join(
        f"- {s.title}\n  {s.content[:500]}" for s in snippets[:12]
    ) or "No live search results."
    prompt = (
        "You are an NSE intraday trading assistant. "
        f"Calendar today is {ist_today_str()} (IST). "
        f"Target trading session: {session_label} ({target_date}).\n"
        "From the market research below, output ONLY valid JSON:\n"
        '{"candidates": ["SYMBOL1", "SYMBOL2"]}\n'
        f"Return up to {candidate_pool} NSE equity symbols (no -EQ suffix). "
        "Prefer liquid large/mid caps with intraday momentum for that session.\n\n"
        f"Research:\n{search_text}\n\n"
        f"Fallback liquid names if needed: {', '.join(watchlist[:15])}"
    )
    raw = ollama_chat(
        model,
        [{"role": "user", "content": prompt}],
        fallback_model,
        use_thinking=use_thinking,
        num_ctx=num_ctx,
    )
    try:
        parsed = extract_json_object(raw)
        items = parsed.get("candidates") or parsed.get("symbols") or []
        out = [str(s).upper().strip().replace("-EQ", "") for s in items if str(s).strip()]
        return out[:candidate_pool]
    except Exception:
        return watchlist[:candidate_pool]


def rank_recommendations(
    model: str,
    fallback_model: str,
    quotes_table: str,
    search_text: str,
    top_n: int,
    target_date: str,
    session_label: str,
    price_basis: str = "live",
    use_thinking: bool = False,
    num_ctx: int = 8192,
) -> list[dict[str, Any]]:
    price_note = ""
    if price_basis == "reference_close":
        price_note = (
            "Prices are last closing levels (market is closed). "
            "Plan entries for the next session open and use wider intraday TP/SL.\n"
        )
    prompt = (
        "You are an NSE intraday trader. "
        f"Target session: {session_label} ({target_date}).\n"
        f"{price_note}"
        "Using quote data below, pick the best intraday setups.\n"
        "Output ONLY valid JSON:\n"
        "{\n"
        '  "recommendations": [\n'
        "    {\n"
        '      "symbol": "RELIANCE",\n'
        '      "side": "BUY",\n'
        '      "confidence": 0.75,\n'
        '      "entry": 2850.0,\n'
        '      "tp": 2884.0,\n'
        '      "sl": 2833.0,\n'
        '      "rationale": "short reason"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        f"Return exactly up to {top_n} recommendations. side must be BUY or SELL.\n"
        "Use LTP as entry baseline. TP/SL must be realistic for intraday.\n\n"
        f"Live quotes:\n{quotes_table}\n\n"
        f"Market context:\n{search_text[:3000]}"
    )
    raw = ollama_chat(
        model,
        [{"role": "user", "content": prompt}],
        fallback_model,
        use_thinking=use_thinking,
        num_ctx=num_ctx,
    )
    parsed = extract_json_object(raw)
    items = parsed.get("recommendations") or []
    if not isinstance(items, list):
        return []
    return items[:top_n]
