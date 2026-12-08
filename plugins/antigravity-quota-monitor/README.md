# Antigravity Quota Monitor Plugin

This plugin keeps `quota-data/antigravity.json` updated for the local Quota
Dashboard by running `antigravity_monitor.py --hook` on `SessionStart` and
`Stop`, and adds a `sync-quota` skill for on-demand refreshes.

Hooks share the dashboard's saved refresh interval (six hours by default).
Repeated turns, including failed checks, do not make extra quota requests.
**Off** disables automatic collection. Keep `--data-dir` pointing at the same
directory as the dashboard so they share the setting. Copy `refresh_schedule.py`
alongside `antigravity_monitor.py` if you move the scripts elsewhere. A one-shot
run without `--hook` checks immediately.

## Install globally in Antigravity

Copy this folder into `~/.gemini/config/plugins/antigravity-quota-monitor/` and
point the command in `hooks.json` at the `antigravity_monitor.py` in your
dashboard checkout (with `--data-dir` pointing at its `quota-data` folder).

**Windows (`hooks.json` command)**

```text
py -3 "C:/path/to/quota-dahsboard/antigravity_monitor.py" --hook --data-dir "C:/path/to/quota-dahsboard/quota-data"
```

**Linux (`hooks.json` command)**

```text
python3 "/path/to/quota-dahsboard/antigravity_monitor.py" --hook --data-dir "/path/to/quota-dahsboard/quota-data"
```
