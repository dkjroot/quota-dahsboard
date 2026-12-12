# Antigravity Quota Monitor Plugin

Adds the `sync-quota` skill so you can refresh `quota-data/antigravity.json`
on demand from inside Antigravity.

For automatic scheduled updates (default every 6 hours) and manual **Refresh**
directly from the dashboard server without running anything extra, install the
official `agy` CLI (`https://antigravity.google/docs/cli/reference`) and the
dashboard's built-in Antigravity provider plugin (`antigravity_monitor.py`)
will query `agy usage --json` automatically.
