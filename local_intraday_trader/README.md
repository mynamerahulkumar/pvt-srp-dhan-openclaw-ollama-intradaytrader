# Local Intraday Trader

Intraday stock recommendations using **OpenClaw**, **Ollama** (`qwen3.5:4b`), **Ollama web search**, and **Dhan** live quotes.

**Architecture guide:** see [ARCHITECTURE.md](ARCHITECTURE.md) for diagrams, module map, and code examples.

## Quick start

From the repository root:

```bash
# 1. Create venv and install deps (use Python 3.12 — avoid default python3.14 on macOS)
rm -rf .venv
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt   # includes dhanhq (PyPI)

# 2. Configure credentials
cp .env.example .env
# Edit .env: DHAN_CLIENT_CODE, DHAN_TOKEN_ID, OLLAMA_API_KEY
#          TELEGRAM_TOKEN_ID, TELEGRAM_CHAT_ID

# 3. Sync OpenClaw Telegram (optional)
python scripts/sync_openclaw_config.py

# 4. Pull model
ollama pull qwen3.5:4b

# 5. Start everything
python start.py
```

## What it does

1. **Ollama web search** — market context for the **target NSE session** (today or next session after hours / weekends).
2. **Local LLM** — shortlists and ranks symbols with BUY/SELL, entry, TP, SL for that session.
3. **Dhan API** — live LTP/OHLC when the market is open; **last close** as reference when LTP is zero after hours.
4. **Streamlit UI** — top N picks anytime (default from `recommendations.top_n` in config; override in sidebar).
5. **Telegram** — morning auto-digest (full scan + send) and on-demand send from UI.

### Anytime scan (next-session picks)

- **Full scan** works when NSE is closed (evenings, weekends). Picks are labeled for the **next trading session** (e.g. “Tomorrow (Mon 26 May)” or “Monday (26 May)”).
- After hours, Dhan may return `ltp=0`; the engine uses **reference close** so entry/TP/SL stay valid (`scan.use_reference_close_after_hours` in `config.yaml`).
- On UI open, `scan.auto_scan_on_startup: true` runs a full scan if there is no fresh cache under `web_runs/`.
- Set `recommendations.top_n` in `config.yaml` (or sidebar / `TOP_N` env) to control how many cards are shown.

## Configuration

Edit [`config.yaml`](config.yaml) or use environment overrides:

| Env | Purpose |
|-----|---------|
| `TOP_N` | Number of recommendations (default from `recommendations.top_n` in config.yaml) |
| `OLLAMA_MODEL` | Local model tag |
| `SL_PCT` / `TP_PCT` | Risk guardrails |
| `DHAN_CLIENT_CODE` / `DHAN_TOKEN_ID` | Dhan credentials |
| `OLLAMA_API_KEY` | Ollama cloud web search |
| `TELEGRAM_TOKEN_ID` | Telegram bot token (alias: `TELEGRAM_BOT_TOKEN`) |
| `TELEGRAM_CHAT_ID` | Your chat or group ID |
| `TELEGRAM_MORNING_TIME` | Override morning send time (e.g. `08:30`) |

### Telegram schedule (`config.yaml`)

```yaml
telegram:
  morning_enabled: true   # in-app scheduler via start.py
  morning_time: "08:30" # IST
  timezone: "Asia/Kolkata"
  weekdays_only: true
```

**Important:** Use **either** in-app scheduler (`morning_enabled: true`) **or** OpenClaw cron (`scripts/register_openclaw_cron.sh`). Disable one to avoid duplicate morning messages.

```bash
# Manual morning brief (scan + Telegram)
python local_intraday_trader/src/daily_brief.py

# Optional: OpenClaw-native cron instead of in-app scheduler
./scripts/register_openclaw_cron.sh
```

## CLI (without UI)

```bash
cd local_intraday_trader/src
python intraday_engine.py --config ../config.yaml --output-dir ../output
```

## OpenClaw

Skill: `skills/local-intraday-trader/SKILL.md`  
Config: `.openclaw-local/openclaw.json`

### Direct mode vs OpenClaw mode

| Mode | Config | Behavior |
|------|--------|----------|
| **Direct** (default) | `openclaw.prefer_direct_scan: true` | Runs `intraday_engine.py` locally. OpenClaw can be running but is **not** used for scans. UI shows **Direct mode**. |
| **OpenClaw** | `openclaw.prefer_direct_scan: false` | Runs scan via `openclaw agent` + `/local-intraday-trader` skill. |

### Two ways to run the gateway

1. **`python start.py`** — starts gateway with repo [`.openclaw-local/openclaw.json`](.openclaw-local/openclaw.json) token.
2. **`ollama launch openclaw --model qwen3.5:4b`** — separate gateway (often `http://127.0.0.1:18789`) with its **own** token in the Web UI URL (`#token=…`).

Do not run both unless you know which token/port the app should use.

**Use `ollama launch` gateway for scans:**

```yaml
# config.yaml
openclaw:
  prefer_direct_scan: false
  gateway_url: "http://127.0.0.1:18789"
```

```bash
# .env — token from your OpenClaw Web UI (#token=...)
OPENCLAW_GATEWAY_TOKEN=your_token_from_ui
OPENCLAW_GATEWAY_URL=http://127.0.0.1:18789
```

**Repo gateway only:**

```bash
export OPENCLAW_CONFIG_PATH="$PWD/.openclaw-local/openclaw.json"
export OPENCLAW_STATE_DIR="$PWD/.openclaw-local/state"
openclaw gateway --force
```

## Outputs

Per run under `local_intraday_trader/web_runs/<run_id>/output/`:

- `recommendations.json`
- `intraday_report.md`
- `tool_trace.json`

## Troubleshooting

### `No recommendations produced` / Dhan quotes show ₹0

1. **Expired token** — Regenerate **Access Token** in Dhan portal → API, update `DHAN_TOKEN_ID` in `.env`.
2. **Data API not subscribed (DH-902)** — Enable **Data APIs** on your Dhan account for live OHLC. Until then, set `scan.allow_llm_without_quotes: true` (default) so scans still return AI-estimated entry/TP/SL (verify at broker).
3. **Ollama** — Run `ollama pull qwen3.5:4b` and `ollama pull qwen2.5:7b`.

### `Intraday scan failed (direct mode)` but OpenClaw is running

This is expected when `prefer_direct_scan: true`. The running gateway is not used. Either:

- Keep direct mode and fix the engine error (Dhan / Ollama), or
- Set `prefer_direct_scan: false` and sync `OPENCLAW_GATEWAY_TOKEN` with your UI token.

### `gateway token mismatch`

OpenClaw CLI and gateway must use the same token. Copy the token from the Web UI (`#token=…`) into `.env` as `OPENCLAW_GATEWAY_TOKEN`, or use the token from `.openclaw-local/openclaw.json` when using `python start.py` only.

```bash
export OPENCLAW_CONFIG_PATH="$PWD/.openclaw-local/openclaw.json"
export OPENCLAW_STATE_DIR="$PWD/.openclaw-local/state"
export OPENCLAW_GATEWAY_TOKEN="$(python3 -c "import json;print(json.load(open('.openclaw-local/openclaw.json'))['gateway']['auth']['token'])")"
openclaw gateway --force
```

### `Ollama chat failed for qwen3.5:4b`

1. Ensure Ollama is running: `ollama serve` or open the Ollama app.
2. Pull models: `ollama pull qwen3.5:4b` and `ollama pull qwen2.5:7b`
3. Keep `ollama.use_thinking: false` in `config.yaml` (required for qwen3.5).

## Disclaimer

Not financial advice. For education and paper trading only.
