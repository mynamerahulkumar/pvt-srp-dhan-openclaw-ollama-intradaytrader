---
name: local-intraday-trader
description: Intraday stock recommendations using Ollama web search, local LLM ranking, and Dhan live quotes.
user-invocable: true
command-dispatch: tool
command-tool: exec
command-arg-mode: raw
---

Invoke as `/local-intraday-trader <raw command>`.

This skill bypasses model planning and dispatches raw command text directly to the `exec` tool.

Use this exact command template in this workspace:
`python3 ./local_intraday_trader/src/intraday_engine.py --config ./local_intraday_trader/config.yaml --output-dir <output_dir>`

Expected outputs under `<output_dir>`:
- `recommendations.json`
- `intraday_report.md`
- `tool_trace.json`
