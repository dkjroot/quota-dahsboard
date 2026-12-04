---
description: Point Claude Code's status line at the Quota Dashboard's quota-data folder
argument-hint: <path to the dashboard's quota-data folder>
allowed-tools: Read, Edit, Write
---

Set up the Quota Dashboard status line for me. The dashboard's `quota-data` folder is: $ARGUMENTS

1. If no folder was given, ask me for the absolute path to it and stop.
2. Read my user settings file (`~/.claude/settings.json`; on Windows `%USERPROFILE%\.claude\settings.json`).
3. If it already has a `statusLine`, show me the current value and ask before replacing it. Don't overwrite it silently.
4. Otherwise add this, keeping every other setting as it is. Use the real absolute path to `quota_statusline.py` inside this plugin (`${CLAUDE_PLUGIN_ROOT}/scripts/quota_statusline.py`) and the folder above, with forward slashes, quoted:

```json
"statusLine": {
  "type": "command",
  "command": "python \"<plugin path>/scripts/quota_statusline.py\" --data-dir \"<quota-data folder>\""
}
```

   On Windows use `py -3` instead of `python` if `python` isn't on my PATH.
5. Tell me to send one message in Claude Code, because the quota only arrives after the first response in a session. Then the dashboard's Claude Code card fills in.

The script only copies the five-hour and weekly percentages and reset times. It needs a Claude.ai Pro or Max login. API-key sessions don't report them.
