---
name: sync-quota
description: Refresh the local Antigravity quota snapshot (antigravity.json) for the Quota Dashboard using the agy CLI or local Antigravity language server.
---

# Sync Antigravity Quota

Use this skill when the user asks to refresh, check, or troubleshoot their
Antigravity quota snapshot for the local Quota Dashboard.

## How it works

- **Inside the dashboard server (`app.py`)**: The built-in Antigravity provider
  plugin (`antigravity_monitor.py`) runs `agy usage --json` in an empty
  temporary directory on the dashboard's shared schedule (default 6 hours) or
  when the user clicks **Refresh**, using zero LLM tokens. If `agy` is not
  installed, the dashboard falls back to `quota-data/antigravity.json`.
- **Standalone (`antigravity_monitor.py`)**: Queries the local Antigravity
  language server (`RetrieveUserQuotaSummary`, falling back to `GetUserStatus`)
  when `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` are set, or runs
  `agy usage --json` otherwise, and atomically writes `quota-data/antigravity.json`
  (strictly `observed_at` and `windows`, no account identifiers or credentials).

## Commands

Run one collection pass from the dashboard repository root:

**Windows (PowerShell)**

```powershell
py -3 antigravity_monitor.py
```

**Linux**

```bash
python3 antigravity_monitor.py
```

Optional flags:
- `--agy <path>` — explicit path to the `agy` CLI executable.
- `--data-dir <path>` — write to a custom snapshot directory (or set `QUOTA_DASHBOARD_DATA_DIR`).
- `--model-filter <text>` — track a specific model pool (for example `gemini` or `claude`).
- `--interval <seconds>` — wake up every N seconds and collect when the shared schedule is due (stop with `Ctrl+C`).

## Window mapping

- `window: "5h"` buckets map to `five_hour`.
- `window: "weekly"` buckets map to `weekly`.
- Across multiple model pools (e.g. Gemini and Claude/GPT), the monitor reports
  the highest `used_percent` per window so the dashboard reflects the tightest
  remaining pool.
