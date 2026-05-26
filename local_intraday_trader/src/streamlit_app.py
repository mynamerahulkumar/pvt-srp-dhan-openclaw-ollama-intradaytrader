#!/usr/bin/env python3
"""Streamlit UI for Intraday Trader."""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st

SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from AI_Web_Assistant import (
    latest_recommendations_path,
    load_recommendations,
    openclaw_status,
    run_intraday_scan,
)
from config_loader import load_config, load_dotenv_repo
from dhan_client import DhanClient
from telegram_notify import credentials_ok, send_recommendations
from trading_calendar import get_scan_target, market_session_ist

IST = ZoneInfo("Asia/Kolkata")


def apply_theme() -> None:
    st.markdown(
        """
        <style>
        :root {
            --brand-navy: #0a1628;
            --brand-blue: #1a4d7a;
            --brand-cyan: #00d4aa;
            --brand-red: #ff4757;
            --brand-green: #2ed573;
            --surface: #0d1117;
            --card: rgba(22, 32, 48, 0.92);
            --border: rgba(0, 212, 170, 0.2);
            --ink: #e8eef5;
            --muted: #8b9cb3;
        }
        .stApp {
            background:
                radial-gradient(ellipse at 20% 0%, rgba(0, 212, 170, 0.12), transparent 50%),
                radial-gradient(ellipse at 80% 100%, rgba(26, 77, 122, 0.25), transparent 50%),
                linear-gradient(180deg, #0a1628 0%, #0d1117 100%);
            color: var(--ink);
        }
        .block-container { padding-top: 1.5rem; max-width: 1280px; }
        .hero-shell {
            background: linear-gradient(135deg, rgba(10, 22, 40, 0.98), rgba(26, 77, 122, 0.85));
            border: 1px solid var(--border);
            border-radius: 20px;
            padding: 1.6rem 2rem;
            margin-bottom: 1.2rem;
            box-shadow: 0 20px 50px rgba(0, 0, 0, 0.35);
        }
        .hero-kicker {
            font-size: 0.75rem;
            text-transform: uppercase;
            letter-spacing: 0.2em;
            color: var(--brand-cyan);
            font-weight: 700;
        }
        .hero-title { font-size: 2rem; font-weight: 800; margin: 0.3rem 0; color: #fff; }
        .hero-copy { color: var(--muted); font-size: 0.95rem; max-width: 720px; }
        .pick-card {
            background: var(--card);
            border: 1px solid var(--border);
            border-radius: 16px;
            padding: 1.1rem 1.2rem;
            margin-bottom: 0.8rem;
            box-shadow: 0 8px 24px rgba(0, 0, 0, 0.25);
        }
        .side-buy {
            display: inline-block;
            background: rgba(46, 213, 115, 0.2);
            color: var(--brand-green);
            padding: 0.2rem 0.65rem;
            border-radius: 8px;
            font-weight: 700;
            font-size: 0.8rem;
        }
        .side-sell {
            display: inline-block;
            background: rgba(255, 71, 87, 0.2);
            color: var(--brand-red);
            padding: 0.2rem 0.65rem;
            border-radius: 8px;
            font-weight: 700;
            font-size: 0.8rem;
        }
        .metric-label { color: var(--muted); font-size: 0.75rem; text-transform: uppercase; }
        .metric-value { font-size: 1.1rem; font-weight: 700; color: #fff; }
        .disclaimer {
            background: rgba(255, 71, 87, 0.08);
            border: 1px solid rgba(255, 71, 87, 0.25);
            border-radius: 12px;
            padding: 0.8rem 1rem;
            font-size: 0.85rem;
            color: var(--muted);
        }
        [data-testid="stSidebar"] { background: rgba(10, 22, 40, 0.95); }
        </style>
        """,
        unsafe_allow_html=True,
    )


def init_session() -> None:
    if "recommendations" not in st.session_state:
        st.session_state.recommendations = None
    if "last_run_mode" not in st.session_state:
        st.session_state.last_run_mode = ""
    if "status_note" not in st.session_state:
        st.session_state.status_note = ""
    if "auto_scan_done" not in st.session_state:
        st.session_state.auto_scan_done = False


def recommendations_fresh(path: Path, max_age_sec: int) -> bool:
    if max_age_sec <= 0:
        return False
    age = datetime.now().timestamp() - path.stat().st_mtime
    return age < max_age_sec


def render_hero(session: str, target_label: str, after_hours: bool) -> None:
    now = datetime.now(IST).strftime("%d %b %Y, %H:%M IST")
    badge = "OPEN" if session == "open" else ("PREOPEN" if session == "preopen" else "CLOSED")
    color = "#2ed573" if session == "open" else ("#feca57" if session == "preopen" else "#ff4757")
    sub = (
        "Market closed — plan for the next session using research and last close."
        if after_hours
        else "AI-ranked NSE setups with live LTP, entry, take-profit and stop-loss levels."
    )
    st.markdown(
        f"""
        <div class="hero-shell">
            <div class="hero-kicker">OpenClaw · Ollama · Dhan</div>
            <h1 class="hero-title">Intraday picks for {target_label}</h1>
            <p class="hero-copy">
                {sub}
                <strong style="color:{color}"> Market {badge}</strong> · {now}
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_pick_card(rec: dict) -> None:
    side = str(rec.get("side", "BUY")).upper()
    side_class = "side-buy" if side == "BUY" else "side-sell"
    conf = float(rec.get("confidence", 0.5))
    st.markdown(
        f"""
        <div class="pick-card">
            <div style="display:flex;justify-content:space-between;align-items:center;">
                <span style="font-size:1.4rem;font-weight:800;color:#fff;">{rec.get('symbol')}</span>
                <span class="{side_class}">{side}</span>
            </div>
            <p style="color:var(--muted);margin:0.5rem 0 0.8rem;font-size:0.9rem;">
                {rec.get('rationale', '')}
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("LTP", f"₹{rec.get('ltp', 0):,.2f}")
    c2.metric("Entry", f"₹{rec.get('entry', 0):,.2f}")
    c3.metric("Take Profit", f"₹{rec.get('tp', 0):,.2f}")
    c4.metric("Stop Loss", f"₹{rec.get('sl', 0):,.2f}")
    c5.metric("Confidence", f"{conf * 100:.0f}%")
    st.progress(conf, text=f"R:R {rec.get('risk_reward', '—')}")


def render_status_strip(cfg) -> None:
    dhan = DhanClient()
    ollama_ok = False
    try:
        import urllib.request

        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3) as resp:
            ollama_ok = resp.status == 200
    except Exception:
        pass
    oc_label, oc_msg = openclaw_status(cfg)
    tg_ok = credentials_ok()
    cols = st.columns(5)
    cols[0].caption("Ollama")
    cols[0].write("Online" if ollama_ok else "Offline")
    cols[1].caption("Dhan API")
    cols[1].write("Connected" if dhan.credentials_ok() else "Missing creds")
    cols[2].caption("OpenClaw")
    cols[2].write(oc_label)
    cols[3].caption("Web search")
    cols[3].write("OK" if os.environ.get("OLLAMA_API_KEY") else "No API key")
    cols[4].caption("Telegram")
    cols[4].write("Ready" if tg_ok else "Not configured")
    if st.session_state.status_note:
        st.info(st.session_state.status_note)
    if oc_msg:
        st.caption(oc_msg)


def main() -> None:
    load_dotenv_repo()
    st.set_page_config(
        page_title="Intraday Trader",
        page_icon="📈",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    apply_theme()
    init_session()
    cfg = load_config()
    scan_target = get_scan_target()

    with st.sidebar:
        st.header("Settings")
        top_n = st.number_input("Top recommendations", 1, 15, cfg.effective_top_n())
        st.caption(f"Default in config.yaml `recommendations.top_n`: {cfg.top_n}")
        os.environ["TOP_N"] = str(int(top_n))
        model = st.text_input("Ollama model", cfg.effective_model())
        os.environ["OLLAMA_MODEL"] = model
        sl_pct = st.number_input("Stop loss %", 0.1, 5.0, cfg.effective_sl_pct(), 0.1)
        os.environ["SL_PCT"] = str(sl_pct)
        tp_pct = st.number_input("Take profit %", 0.1, 10.0, cfg.effective_tp_pct(), 0.1)
        os.environ["TP_PCT"] = str(tp_pct)
        auto_refresh = st.checkbox(
            "Auto full scan on stale data",
            value=cfg.auto_refresh_seconds > 0,
        )
        st.caption(
            f"Auto scan on UI open: {'on' if cfg.auto_scan_on_startup else 'off'} "
            "(config `scan.auto_scan_on_startup`)"
        )
        st.divider()
        st.subheader("Telegram")
        st.caption(f"Morning send: **{cfg.effective_morning_time()}** IST")
        st.caption(f"Scheduler: {'on' if cfg.telegram_morning_enabled else 'off'} (see config.yaml)")
        st.caption("TELEGRAM_TOKEN_ID + TELEGRAM_CHAT_ID in .env")
        st.divider()
        st.caption("Requires DHAN_CLIENT_CODE + DHAN_TOKEN_ID in .env")
        st.caption("OLLAMA_API_KEY enables live web search")

    session = market_session_ist()
    render_hero(session, scan_target.session_label, scan_target.is_after_hours)
    render_status_strip(cfg)

    col_a, col_b, col_c, col_d, col_e = st.columns(5)
    with col_a:
        full_scan = st.button("Full scan", type="primary", use_container_width=True)
    with col_b:
        price_refresh = st.button("Refresh prices", use_container_width=True)
    with col_c:
        load_cached = st.button("Load latest", use_container_width=True)
    with col_d:
        send_telegram = st.button("Send to Telegram", use_container_width=True)
    with col_e:
        scan_and_send = st.button("Scan + Send", use_container_width=True)

    latest = latest_recommendations_path()
    cache_stale = not latest or not recommendations_fresh(latest, cfg.auto_refresh_seconds)

    if (
        st.session_state.recommendations is None
        and latest
        and not cache_stale
        and not full_scan
    ):
        st.session_state.recommendations = load_recommendations(latest)

    need_auto_startup = (
        cfg.auto_scan_on_startup
        and not st.session_state.auto_scan_done
        and st.session_state.recommendations is None
        and cache_stale
    )
    need_stale_refresh = (
        auto_refresh
        and st.session_state.recommendations is None
        and cache_stale
    )

    if full_scan or need_auto_startup or need_stale_refresh:
        label = scan_target.session_label
        with st.spinner(f"Running full intraday scan for {label} (search + LLM + Dhan)…"):
            try:
                result = run_intraday_scan(price_only=False)
                st.session_state.recommendations = result.recommendations
                st.session_state.last_run_mode = result.run_mode
                st.session_state.status_note = result.status_note
                st.session_state.auto_scan_done = True
            except Exception as exc:
                st.error(str(exc))

    if price_refresh:
        with st.spinner("Refreshing live prices from Dhan…"):
            try:
                result = run_intraday_scan(price_only=True)
                st.session_state.recommendations = result.recommendations
                st.session_state.status_note = result.status_note
            except Exception as exc:
                st.error(str(exc))

    if load_cached and latest:
        st.session_state.recommendations = load_recommendations(latest)

    if scan_and_send:
        with st.spinner("Full scan and Telegram send…"):
            try:
                if not credentials_ok():
                    st.error("Set TELEGRAM_TOKEN_ID and TELEGRAM_CHAT_ID in .env")
                else:
                    from daily_brief import run_morning_brief

                    result = run_morning_brief()
                    st.session_state.recommendations = result["scan"]
                    st.session_state.status_note = "Scan complete; sent to Telegram."
                    st.success("Sent to Telegram.")
            except Exception as exc:
                st.error(str(exc))

    data = st.session_state.recommendations

    if send_telegram and data:
        with st.spinner("Sending to Telegram…"):
            try:
                if not credentials_ok():
                    st.error("Set TELEGRAM_TOKEN_ID and TELEGRAM_CHAT_ID in .env")
                else:
                    send_recommendations(data, parse_mode=cfg.telegram_parse_mode)
                    st.success("Sent to Telegram.")
            except Exception as exc:
                st.error(str(exc))
    elif send_telegram and not data:
        st.warning("No recommendations to send. Run a full scan first.")
    if not data:
        st.warning(
            "No recommendations yet. Click **Full scan** — works anytime, including when the market is closed."
        )
        return

    recs = data.get("recommendations", [])
    meta_cols = st.columns(5)
    meta_cols[0].metric("Picks", len(recs))
    meta_cols[1].metric("Target", data.get("target_session_label", "—"))
    meta_cols[2].metric("Market now", data.get("market_session", "—").upper())
    meta_cols[3].metric("Prices", data.get("price_basis", "—"))
    meta_cols[4].metric("Updated", (data.get("generated_at") or "—")[:19])

    if data.get("search_note"):
        st.caption(f"Research: {data['search_note']}")

    if not recs:
        st.info(
            "Scan completed but no picks passed risk filters. "
            "Check Dhan credentials and Ollama models, then try again."
        )
        return

    st.subheader(f"Top {len(recs)} intraday setups")
    for rec in recs:
        render_pick_card(rec)

    with st.expander("Full report"):
        report_path = latest.parent / "intraday_report.md" if latest else None
        if report_path and report_path.exists():
            st.markdown(report_path.read_text(encoding="utf-8"))
        else:
            st.json(data)

    st.markdown(
        """
        <div class="disclaimer">
        <strong>Disclaimer:</strong> This tool is for education and paper trading only.
        Not financial advice. Past performance does not guarantee future results.
        Always verify prices with your broker before placing orders.
        </div>
        """,
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
