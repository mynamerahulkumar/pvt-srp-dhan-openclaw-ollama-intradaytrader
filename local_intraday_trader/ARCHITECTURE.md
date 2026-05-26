# Intraday Trader — Architecture

This document explains how the **Local Intraday Trader** is structured: which modules exist, how data flows from web search → LLM → Dhan → UI, and where to change behavior.

For setup and run instructions, see [README.md](README.md).

---

## High-level overview

The app answers one question: **“What are the best NSE intraday setups for the target session (today or next open), with entry, take-profit (TP), and stop-loss (SL)?”**

Scans run **anytime** — including after market close and on weekends — with picks labeled for the next NSE session and reference-close prices when live LTP is unavailable.

It combines four systems:

| System | Role |
|--------|------|
| **Ollama web search** (cloud API) | Today’s market news and mover context |
| **Ollama local LLM** (`qwen3.5:4b`) | Pick symbols and rank BUY/SELL ideas |
| **Dhan API** | Live LTP and OHLC for NSE equities |
| **OpenClaw** (optional) | Runs the Python engine via `/local-intraday-trader` skill |

Nothing places real orders. Output is JSON + a markdown report for the Streamlit dashboard.

---

## Repository layout

```
OpenClaw-Ollama-Local-Trader/
├── start.py                          # Single entry: preflight + gateway + Streamlit
├── .env                              # Secrets (gitignored)
├── .env.example
├── .openclaw-local/
│   └── openclaw.json                 # Ollama provider, default model, gateway token
├── skills/
│   └── local-intraday-trader/
│       └── SKILL.md                  # OpenClaw slash command → exec intraday_engine.py
├── bkp_dhan/
│   └── DhanHQ-py-main/src/dhanhq/    # Vendored Dhan SDK (no pip install)
└── local_intraday_trader/
    ├── config.yaml                   # Defaults: top_n, SL/TP %, search query, watchlist
    ├── ARCHITECTURE.md               # This file
    ├── README.md
    ├── cache/
    │   └── scrip_master.csv          # Cached Dhan instrument master
    ├── web_runs/
    │   └── <run_id>/output/
    │       ├── recommendations.json  # Primary UI payload
    │       ├── intraday_report.md
    │       └── tool_trace.json
    └── src/
        ├── config_loader.py          # YAML + env → AppConfig
        ├── trading_calendar.py       # NSE session / next trading day (IST)
        ├── runtime_env.py            # Shared .env + OpenClaw env
        ├── ollama_research.py        # Web search + LLM JSON prompts
        ├── symbol_resolver.py        # SYMBOL → security_id
        ├── dhan_client.py            # Live quotes wrapper
        ├── intraday_engine.py        # Full scan pipeline
        ├── telegram_notify.py        # Format + send Telegram messages
        ├── daily_brief.py            # Full scan + Telegram (morning job)
        ├── scheduler.py              # APScheduler morning trigger
        ├── AI_Web_Assistant.py       # OpenClaw vs direct subprocess
        └── streamlit_app.py          # Dashboard UI
scripts/
    ├── sync_openclaw_config.py       # Patch openclaw.json from .env
    └── register_openclaw_cron.sh     # Optional OpenClaw cron job
```

---

## System architecture diagram

```mermaid
flowchart TB
    subgraph entry [Entry]
        StartPy[start.py]
        CLI[intraday_engine.py CLI]
    end

    subgraph ui [Presentation]
        ST[streamlit_app.py]
    end

    subgraph orchestration [Orchestration]
        AW[AI_Web_Assistant.py]
        OC[OpenClaw gateway]
        Skill["/local-intraday-trader skill"]
    end

    subgraph engine [Analysis engine]
        IE[intraday_engine.run_scan]
        OR[ollama_research]
        SR[symbol_resolver]
        DC[dhan_client]
    end

    subgraph external [External services]
        OSearch[Ollama cloud web_search]
        OLLM[Ollama local chat qwen3.5:4b]
        Dhan[Dhan REST marketfeed]
    end

    subgraph artifacts [Artifacts]
        JSON[recommendations.json]
        MD[intraday_report.md]
        TRACE[tool_trace.json]
    end

    StartPy --> OC
    StartPy --> ST
    ST --> AW
    AW -->|healthy| Skill
    Skill --> OC
    OC --> IE
    AW -->|fallback| IE
    CLI --> IE

    IE --> OR
    IE --> SR
    IE --> DC
    OR --> OSearch
    OR --> OLLM
    SR --> Dhan
    DC --> Dhan

    IE --> JSON
    IE --> MD
    IE --> TRACE
    JSON --> ST
```

---

## Full scan sequence diagram

A **full scan** runs when the user clicks “Full scan” in the UI (or on stale auto-refresh).

```mermaid
sequenceDiagram
    participant UI as streamlit_app
    participant AW as AI_Web_Assistant
    participant IE as intraday_engine
    participant WS as ollama_research
    participant LLM as Ollama local
    participant SR as symbol_resolver
    participant DH as dhan_client
    participant API as Dhan API

    UI->>AW: run_intraday_scan(price_only=false)
    AW->>IE: subprocess or OpenClaw exec
    IE->>WS: web_search(query)
    WS-->>IE: search snippets
    IE->>LLM: pick_candidates(snippets)
    LLM-->>IE: JSON candidates
    IE->>SR: resolve_symbols(candidates)
    SR-->>IE: security_ids
    IE->>DH: fetch_quotes(resolved)
    DH->>API: POST /marketfeed/ohlc
    API-->>DH: LTP OHLC volume
    DH-->>IE: QuoteSnapshot list
    IE->>LLM: rank_recommendations(quotes_table)
    LLM-->>IE: JSON recommendations
    IE->>IE: apply_risk_guardrails
    IE-->>AW: recommendations.json
    AW-->>UI: ScanRunResult
```

A **price-only refresh** skips web search and LLM; it only updates `ltp` on existing picks via Dhan.

---

## Module responsibilities

### `start.py` (repo root)

Bootstraps the whole stack:

1. Loads `.env`
2. Checks Ollama, Dhan credentials, optional `OLLAMA_API_KEY`
3. Starts `openclaw gateway --force` in the background
4. Runs `streamlit run local_intraday_trader/src/streamlit_app.py`
5. Stops the gateway on Ctrl+C

**Example — what it does on launch:**

```python
# Simplified from start.py
load_env()
check_ollama()      # GET http://localhost:11434/api/tags
check_dhan()        # DHAN_CLIENT_CODE + DHAN_TOKEN_ID set?
gateway_proc = subprocess.Popen(["openclaw", "gateway", "--force"], env=openclaw_env())
subprocess.call(["streamlit", "run", "local_intraday_trader/src/streamlit_app.py"])
```

---

### `config_loader.py`

Loads [`config.yaml`](config.yaml) into an `AppConfig` dataclass. Environment variables override YAML at runtime.

**Example — reading config in any module:**

```python
from config_loader import load_config, load_dotenv_repo

load_dotenv_repo()
cfg = load_config()
print(cfg.top_n)              # 5
print(cfg.effective_model())  # qwen3.5:4b, or OLLAMA_MODEL env
print(cfg.effective_sl_pct()) # 0.6, or SL_PCT env
```

---

### `trading_calendar.py`

IST helpers that decide **which session** a scan targets:

| Function | Purpose |
|----------|---------|
| `market_session_ist()` | `preopen` (9:00–9:15), `open` (9:15–15:30), or `closed` |
| `next_trading_day()` | Calendar date picks are for (today intraday, or next weekday after 15:30 / weekend) |
| `target_session_label()` | UI copy: `"Today"`, `"Tomorrow (Mon 26 May)"`, etc. |
| `is_after_hours()` | Weekends or outside 9:00–15:30 on weekdays |
| `get_scan_target()` | `ScanTarget` bundle used by `intraday_engine.run_scan` |

**Example:**

```python
from trading_calendar import get_scan_target

target = get_scan_target()
print(target.session_label)   # "Tomorrow (Mon 26 May)"
print(target.trading_date)    # date(2026, 5, 26)
print(target.is_after_hours)  # True on Sunday evening
```

---

### `ollama_research.py`

Two responsibilities:

1. **Web search** — `POST https://ollama.com/api/web_search` with `OLLAMA_API_KEY`
2. **Local LLM** — `POST http://localhost:11434/api/chat` for JSON-only replies

**Example — web search:**

```python
from ollama_research import web_search

snippets, note = web_search(
    "NSE India intraday stocks today top movers news 2026-05-24",
    max_results=8,
)
# snippets[0].title, snippets[0].content
# note: "Fetched 8 web search results." or error if no API key
```

**Example — candidate extraction (LLM returns JSON):**

```python
from ollama_research import pick_candidates

symbols = pick_candidates(
    model="qwen3.5:4b",
    fallback_model="qwen2.5:7b",
    snippets=snippets,
    watchlist=["RELIANCE", "HDFCBANK", "INFY"],
    candidate_pool=20,
    target_date="2026-05-26",
    session_label="Tomorrow (Mon 26 May)",
)
# ["RELIANCE", "TATASTEEL", "INFY", ...]
```

**Example — final ranking prompt output shape:**

```json
{
  "recommendations": [
    {
      "symbol": "RELIANCE",
      "side": "BUY",
      "confidence": 0.78,
      "entry": 2850.0,
      "tp": 2884.0,
      "sl": 2833.0,
      "rationale": "Gap-up momentum with volume expansion"
    }
  ]
}
```

---

### `symbol_resolver.py`

Maps NSE trading symbols (e.g. `RELIANCE`) to Dhan `security_id` using the official scrip master CSV.

**Example:**

```python
from symbol_resolver import resolve_symbols

resolved = resolve_symbols(["RELIANCE", "INFY"], exchange_segment="NSE_EQ")
# [ResolvedSymbol(symbol='RELIANCE', security_id='2885', exchange_segment='NSE_EQ'), ...]
```

CSV is cached at `local_intraday_trader/cache/scrip_master.csv` for 24 hours (configurable).

---

### `dhan_client.py`

Thin wrapper over vendored `dhanhq`:

```python
from dhanhq import DhanContext, dhanhq

ctx = DhanContext(client_id, access_token)
dhan = dhanhq(ctx)
dhan.ohlc_data({"NSE_EQ": [1333, 11536]})
```

**Example — fetch live quotes:**

```python
from dhan_client import DhanClient

client = DhanClient()  # reads DHAN_CLIENT_CODE, DHAN_TOKEN_ID from env
resolved = client.resolve(["RELIANCE", "HDFCBANK"])
quotes = client.fetch_quotes(resolved)

for q in quotes:
    print(q.symbol, q.ltp, q.change_pct)
# RELIANCE 2850.5 1.23
```

`QuoteSnapshot` fields: `symbol`, `ltp`, `open`, `high`, `low`, `volume`, `change_pct`, `price_mode` (`live` or `reference_close`).

When `ltp <= 0` but `close > 0` (common after hours), `fetch_quotes_with_basis()` sets `ltp = close` and returns `price_basis: reference_close` in the scan payload.

---

### `intraday_engine.py` (core pipeline)

Central function: **`run_scan(output_dir, config_path, price_only=False)`**.

**Full scan steps (in order):**

| Step | Function | Output |
|------|----------|--------|
| 1 | `web_search()` | News snippets |
| 2 | `pick_candidates()` | Up to 20 symbols |
| 3 | `dhan.resolve()` + `fetch_quotes()` | Live OHLC table |
| 4 | `rank_recommendations()` | Raw LLM picks |
| 5 | `apply_risk_guardrails()` | Clamped TP/SL, min R:R |
| 6 | `rule_based_fallback()` | Fills gaps if LLM returns too few |
| 7 | `_write_artifacts()` | JSON + MD + trace |

**Example — run from CLI:**

```bash
cd local_intraday_trader/src
python intraday_engine.py \
  --config ../config.yaml \
  --output-dir ../output
```

**Example — risk guardrails (deterministic, after LLM):**

```python
# For a BUY at entry=1000, SL_PCT=0.6, TP_PCT=1.2:
#   sl = 1000 * (1 - 0.006) = 994.0
#   tp = 1000 * (1 + 0.012) = 1012.0
# Drops pick if reward/risk < min_risk_reward (default 1.5)

guarded = apply_risk_guardrails(
    {"symbol": "RELIANCE", "side": "BUY", "entry": 2850, "tp": 2900, "sl": 2820},
    quote_snapshot,
    cfg,
)
```

**Example — output `recommendations.json`:**

```json
{
  "generated_at": "2026-05-24T10:30:00+05:30",
  "market_session": "open",
  "search_note": "Fetched 8 web search results.",
  "search_query": "NSE India intraday stocks today top movers news 2026-05-24",
  "run_mode": "full_scan",
  "model": "qwen3.5:4b",
  "top_n": 5,
  "recommendations": [
    {
      "symbol": "RELIANCE",
      "side": "BUY",
      "confidence": 0.78,
      "entry": 2850.0,
      "ltp": 2848.0,
      "tp": 2884.2,
      "sl": 2832.9,
      "rationale": "Gap-up momentum with volume expansion",
      "risk_reward": 2.0
    }
  ]
}
```

---

### `AI_Web_Assistant.py`

Bridges the UI and the engine. Tries **OpenClaw first**, then **direct Python** if the gateway is down.

**Example — OpenClaw path:**

```python
# build_slash_command() produces:
"/local-intraday-trader python3 ./local_intraday_trader/src/intraday_engine.py --config ... --output-dir ..."

subprocess.run([
    "openclaw", "agent", "--local",
    "--session-id", "intraday-20260524_103000_123",
    "--message", slash_message,
    "--timeout", "300",
], env=openclaw_env())
```

**Example — UI entry point:**

```python
from AI_Web_Assistant import run_intraday_scan

result = run_intraday_scan(price_only=False)
print(result.run_mode)          # "openclaw" or "direct"
print(result.recommendations)   # parsed dict from recommendations.json
```

Each run gets a unique folder:

```
web_runs/20260524_103045_678/output/recommendations.json
```

---

### `streamlit_app.py`

Renders the dashboard:

- Loads cached recommendations if younger than `auto_refresh_seconds`
- Sidebar overrides `TOP_N`, `OLLAMA_MODEL`, `SL_PCT`, `TP_PCT` via `os.environ`
- Buttons: **Full scan**, **Refresh prices**, **Load latest**, **Send to Telegram**, **Scan + Send**
- Renders pick cards with LTP, entry, TP, SL, confidence

**Example — triggering a scan from UI logic:**

```python
if full_scan:
    with st.spinner("Running full intraday scan..."):
        result = run_intraday_scan(price_only=False)
        st.session_state.recommendations = result.recommendations
```

---

## Telegram delivery

```mermaid
flowchart TB
    subgraph triggers [Triggers]
        Sched[scheduler.py APScheduler]
        UI[streamlit Send / Scan+Send]
        CLI[daily_brief.py CLI]
    end
    Brief[daily_brief.run_morning_brief]
    Scan[intraday_engine.run_scan]
    TG[telegram_notify.send_recommendations]
    API[Telegram Bot API]

    Sched --> Brief
    UI --> TG
    CLI --> Brief
    Brief --> Scan
    Brief --> TG
    TG --> API
```

| Module | Role |
|--------|------|
| `telegram_notify.py` | `format_recommendations()`, `send_message()` via Bot API |
| `daily_brief.py` | `run_scan()` then `send_recommendations()` |
| `scheduler.py` | Cron at `config.telegram.morning_time` (IST, Mon–Fri) |
| `start.py` | Starts scheduler when `telegram.morning_enabled` |

**Example — send current picks from code:**

```python
from telegram_notify import send_recommendations
import json

payload = json.loads(Path("web_runs/.../recommendations.json").read_text())
send_recommendations(payload)
```

OpenClaw Telegram channel is configured in `.openclaw-local/openclaw.json`; run `python scripts/sync_openclaw_config.py` after editing `.env`.

---

## OpenClaw integration

```mermaid
flowchart LR
    UI[Streamlit] --> AW[AI_Web_Assistant]
    AW -->|openclaw agent| GW[Gateway]
    GW --> Skill["/local-intraday-trader"]
    Skill --> Exec[exec tool]
    Exec --> PY[intraday_engine.py]
    AW -->|fallback| PY
```

| File | Purpose |
|------|---------|
| `skills/local-intraday-trader/SKILL.md` | Declares `command-tool: exec` and command template |
| `.openclaw-local/openclaw.json` | Registers `qwen3.5:4b`, gateway auth token |

The skill does **not** let the model improvise steps—it runs one fixed shell command (raw exec).

---

## Configuration flow

```mermaid
flowchart LR
    YAML[config.yaml] --> CL[config_loader.AppConfig]
    ENV[.env + sidebar] --> CL
    CL --> IE[intraday_engine]
    CL --> ST[streamlit_app]
```

| Setting | YAML key | Env override |
|---------|----------|--------------|
| Number of picks | `recommendations.top_n` | `TOP_N` |
| Model | `ollama.model` | `OLLAMA_MODEL` |
| Stop loss % | `risk.default_sl_pct` | `SL_PCT` |
| Take profit % | `risk.default_tp_pct` | `TP_PCT` |
| Search query | `search.query_template` | — |
| Watchlist fallback | `watchlist_fallback` | — |
| Morning Telegram time | `telegram.morning_time` | `TELEGRAM_MORNING_TIME` |
| In-app morning job | `telegram.morning_enabled` | — |

---

## External dependencies

| Dependency | Endpoint / path | Required? |
|------------|-----------------|-----------|
| Ollama local | `http://localhost:11434` | Yes (LLM) |
| Ollama web search | `https://ollama.com/api/web_search` | Optional (`OLLAMA_API_KEY`) |
| Dhan API | `https://api.dhan.co/v2` | Yes (live prices) |
| OpenClaw CLI | `openclaw gateway` | Optional (direct fallback works) |
| Telegram Bot API | `api.telegram.org` | Optional (alerts) |

---

## Error handling and fallbacks

| Failure | Behavior |
|---------|----------|
| No `OLLAMA_API_KEY` | Uses `watchlist_fallback` from config; search_note explains limitation |
| OpenClaw down | `AI_Web_Assistant` runs `intraday_engine.py` directly |
| LLM invalid JSON | `rule_based_fallback()` ranks by `abs(change_pct)` |
| Unknown symbol | Dropped in `symbol_resolver`; watchlist used if pool empty |
| Dhan auth missing | Raises clear error before scan |
| LLM model missing | Tries `ollama.model_fallback` (`qwen3:4b`) |
| Telegram not configured | Morning scheduler skipped; UI send shows error |

---

## Extending the app

| Goal | Where to change |
|------|-----------------|
| More / fewer picks | `config.yaml` → `recommendations.top_n` |
| Tighter stops | `risk.default_sl_pct` |
| Different universe | `search.query_template` or `watchlist_fallback` |
| Add fundamentals filter | After `fetch_quotes()`, before `rank_recommendations()` |
| Auto place orders | **Not implemented** — would need new module calling Dhan order API |
| Different exchange | `dhan.exchange_segment` in config |

---

## Security notes

- Store `DHAN_TOKEN_ID` and `OLLAMA_API_KEY` only in `.env` (gitignored).
- `.env.example` documents variable names without real secrets.
- The app reads market data only; it does not submit orders.

---

## Related docs

- [README.md](README.md) — install and run
- [bkp_dhan/dhanapi.md](../bkp_dhan/dhanapi.md) — Dhan trading API reference
- [Ollama web search](https://docs.ollama.com/capabilities/web-search) — cloud search API
