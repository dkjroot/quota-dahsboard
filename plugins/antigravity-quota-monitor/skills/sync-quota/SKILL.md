---
name: sync-quota
description: Refresh the local Antigravity quota snapshot (antigravity.json) for the Quota Dashboard using the local Antigravity language server.
---

# Sync Antigravity Quota

Use this skill when the user asks to refresh, check, or troubleshoot their
Antigravity quota snapshot for the local Quota Dashboard.

## How it works

The monitor queries the local Antigravity language server's quota-only endpoint
(`RetrieveUserQuotaSummary`, falling back to `GetUserStatus` if unavailable)
over loopback HTTP using `ANTIGRAVITY_LS_ADDRESS` and
`ANTIGRAVITY_CSRF_TOKEN`, then atomically writes `antigravity.json` (strictly
`observed_at` and `windows`, no account identifiers or credentials) into the
dashboard's `quota-data/` directory.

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
- `--data-dir <path>` — write to a custom snapshot directory (or set `QUOTA_DASHBOARD_DATA_DIR`).
- `--model-filter <text>` — track a specific model pool (for example `gemini` or `claude`).
- `--interval <seconds>` — keep polling until stopped with `Ctrl+C`.

## Window mapping

- `window: "5h"` buckets map to `five_hour`.
- `window: "weekly"` buckets map to `weekly`.
- Across multiple model pools (e.g. Gemini and Claude/GPT), the monitor reports
  the highest `used_percent` per window so the dashboard reflects the tightest
  remaining pool.
