# Quota Dashboard

**[Support my work on Buy Me a Coffee](https://buymeacoffee.com/dkjroot)**

### Free to use. Please help keep it that way.

I develop this project to be freely available to everyone, supported, if at all, by voluntary contributions. I do not want other people to profit from my work by selling copies, putting it behind a paywall, or building a paid application or hosted service around it. I ask you to respect that intention: please keep this work freely available, credit its origins, and direct people to [my official GitHub repository](https://github.com/dkjroot/quota-dahsboard) for the software.

If you want to help fund my development, please contribute **directly to me** through [Buy Me a Coffee](https://buymeacoffee.com/dkjroot). Paying a distributor or hosting provider does not fund my work unless I explicitly say otherwise. There is no obligation to contribute.

This request is voluntary. The [GNU General Public License v3.0](LICENSE) governs use and redistribution.

## Run it

I wanted somewhere to glance at how much of my five-hour and weekly allowances I'd used in Codex, Antigravity and Claude Code. This is a little local Python and JavaScript web app for that. It needs Python 3.10 or newer and comes with everything else it needs to serve the dashboard.

From the project directory, run the command for your system.

**Windows (PowerShell)**

```powershell
.\run.ps1
```

**Linux**

```bash
python3 app.py
```

Open [the dashboard](http://127.0.0.1:8866) in your browser. Click **Refresh** to check now, or set **Auto-refresh** in the page. It checks every two minutes by default while the page is open and remembers your setting in that browser. Use `--port` if you need a different port. The server listens on your own machine.

### Codex

Sign in to Codex with ChatGPT. On Windows the dashboard looks for `codex.exe` on your PATH, then checks the registered Codex Desktop app. On Linux it looks for `codex` on your PATH. If your installation uses a Windows npm command shim or the executable is elsewhere, add `--codex` followed by the quoted path to the native executable to the launch command.

The dashboard uses `quota-data/codex.json` when present. Otherwise it asks your installed Codex CLI for the account's main Codex quota. The [Codex App Server quota read](https://developers.openai.com/codex/app-server/#6-rate-limits-chatgpt) contacts OpenAI through your existing Codex login. The dashboard does not open auth files, conversation logs or session databases. It shows the quota windows returned for your account and leaves missing windows blank.

### Antigravity

`antigravity_monitor.py` reads your local Antigravity language server (`GetUserStatus`) using the `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` environment variables and writes `quota-data/antigravity.json`. It only writes the observation timestamp and window percentages/reset times — no account details or tokens.

Run it once from an Antigravity terminal (or any shell with those environment variables set):

**Windows (PowerShell)**

```powershell
py -3 antigravity_monitor.py
```

**Linux**

```bash
python3 antigravity_monitor.py
```

To keep polling in the background, pass `--interval` in seconds (stop with `Ctrl+C`), and pass `--data-dir` (or set `QUOTA_DASHBOARD_DATA_DIR`) if your snapshot directory is elsewhere. Use `--model-filter` (for example `--model-filter gemini`) if you only want to track one model pool; otherwise it reports the highest usage across active pools.

**Windows (PowerShell)**

```powershell
py -3 antigravity_monitor.py --interval 60
```

**Linux**

```bash
python3 antigravity_monitor.py --interval 60
```

To have Antigravity update the snapshot automatically on session start and after each turn, copy `plugins/antigravity-quota-monitor/` into `~/.gemini/config/plugins/antigravity-quota-monitor/` and point the command in its `hooks.json` at your checkout's `antigravity_monitor.py` (see `plugins/antigravity-quota-monitor/README.md`).

Note: Antigravity's local `GetUserStatus` response only exposes one active quota window (`remainingFraction` and `resetTime`) per model pool rather than separate five-hour and weekly counters at the same time. Resets within five hours map to the five-hour window (leaving weekly blank), and resets between five hours and seven days map to the weekly window.

### Claude Code

Sign in to Claude Code with a Claude.ai Pro or Max account. API-key logins don't report quota. The dashboard finds `claude` on your PATH (add `--claude` followed by the quoted path to the executable if it's elsewhere) and asks it for your quota with one tiny Haiku request, the same way it asks Codex. Nothing else is loaded for that request: no tools, no settings, no hooks and no project files, and it runs from an empty temporary folder. It never reads your credentials or conversations. It works the same whether you normally use the desktop app or the terminal.

Each request spends a few thousand Haiku tokens, which counts against your quota a very small amount. The dashboard asks at most once a minute, so Refresh within a minute of the last check reuses that reading. If `claude` isn't installed or the request fails, it falls back to `quota-data/claude-code.json` when that exists, and otherwise shows the problem.

#### Optional: status line plugin

If you'd rather not spend any quota on checking, there's a Claude Code plugin in `claude-code-plugin/`. It's a status line script that copies the five-hour and weekly numbers Claude Code already has into `quota-data/claude-code.json`. It only runs in the terminal `claude` app, not the desktop app, and only updates after each reply, so it's only as fresh as your last message. It needs Python 3.10 or newer on your PATH.

Add this to `~/.claude/settings.json` (on Windows that's `C:\Users\you\.claude\settings.json`) with your own paths.

```json
"statusLine": {
  "type": "command",
  "command": "python \"/path/to/claude-code-plugin/scripts/quota_statusline.py\" --data-dir \"/path/to/quota-data\""
}
```

On Windows, use `py -3` in place of `python` and forward slashes in the paths. The dashboard prefers a live reading from the CLI whenever it can get one, so the file only matters as the fallback.

### Plug in another monitor

Have each monitor write its quota snapshot into `quota-data/` at the project root. Use `--data-dir` followed by a directory path to put them somewhere else. The dashboard rereads them on every check. Antigravity shows **Waiting for monitor** until its file appears. Claude Code is read live as described above, and its file is the fallback.

| Service | Filename |
| --- | --- |
| Codex | `codex.json` |
| Antigravity | `antigravity.json` |
| Claude Code | `claude-code.json` |

Write UTF-8 JSON in this shape.

```json
{
  "observed_at": 1796389200,
  "windows": {
    "five_hour": {"used_percent": 42, "resets_at": 1796407200},
    "weekly": {"used_percent": 18.5, "resets_at": 1796994000}
  }
}
```

`observed_at` is when the monitor took the reading. It and `resets_at` are integer Unix timestamps in seconds. `used_percent` runs from 0 to 100 and accepts decimals. Use `null` for an unknown reset time, and omit a window or set it to `null` if the provider has no reading for it. Keep the file under 16 KiB and put only quota data in it.

Publish each snapshot by writing a temporary file in the same directory and replacing the destination once the write completes, for example with Python's `os.replace`. Your monitor can use whatever collection method and schedule suit its provider. The dashboard's Refresh button rereads the file your monitor has already published.

## Run the checks

**Windows (PowerShell)**

```powershell
py -3 run_tests.py
```

**Linux**

```bash
python3 run_tests.py
```
