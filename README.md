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

Open [the dashboard](http://127.0.0.1:8866) in your browser. **Auto-refresh** checks every six hours while the page is open. Pick a shorter interval and it will switch back to every six hours six hours after you picked it, even if you close the tab. **Off** stays off until you change it. Tabs reuse the last check while it's still within the selected interval. Click **Refresh** to check now.

Use `--port` if you need a different port. The server listens on your own machine. With the dashboard closed, leaving the server running makes no quota requests on its own. The selected interval is saved in `quota-data/refresh-state.sqlite3` and shared by tabs, server restarts and the Antigravity monitor. Automatic checks reuse the saved result until the interval is up, even if an older tab asks more often. Failed checks wait for the same interval before trying again. **Off** stops automatic requests from both the dashboard and Antigravity hooks; **Refresh** still checks on demand. After updating, reload any open dashboard tabs to use the shared setting.

### Codex

Sign in to Codex with ChatGPT. On Windows the dashboard looks for `codex.exe` on your PATH, then checks the registered Codex Desktop app. On Linux it looks for `codex` on your PATH. If your installation uses a Windows npm command shim or the executable is elsewhere, add `--codex` followed by the quoted path to the native executable to the launch command.

The dashboard uses `quota-data/codex.json` when present. Otherwise it asks your installed Codex CLI for the account's main Codex quota. The [Codex App Server quota read](https://developers.openai.com/codex/app-server/#6-rate-limits-chatgpt) contacts OpenAI through your existing Codex login. The dashboard does not open auth files, conversation logs or session databases. It shows the quota windows returned for your account and leaves missing windows blank.

### Antigravity

`antigravity_monitor.py` reads your local Antigravity language server (`RetrieveUserQuotaSummary`, falling back to `GetUserStatus` on older versions) using the `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` environment variables and writes both your five-hour and weekly quota windows to `quota-data/antigravity.json`. It only writes the observation timestamp and window percentages/reset times — no account details or tokens.

Run it once from an Antigravity terminal (or any shell with those environment variables set):

**Windows (PowerShell)**

```powershell
py -3 antigravity_monitor.py
```

**Linux**

```bash
python3 antigravity_monitor.py
```

To keep polling in the background, pass `--interval` in seconds (stop with `Ctrl+C`), and pass `--data-dir` (or set `QUOTA_DASHBOARD_DATA_DIR`) if your snapshot directory is elsewhere. This is how often the monitor wakes up: it only makes a quota request when the dashboard's shared interval allows it. A one-shot run without `--interval` or `--hook` checks immediately. Use `--model-filter` (for example `--model-filter gemini` or `--model-filter claude`) if you only want to track one model pool; otherwise it reports the highest usage across active pools for each window.

**Windows (PowerShell)**

```powershell
py -3 antigravity_monitor.py --interval 60
```

**Linux**

```bash
python3 antigravity_monitor.py --interval 60
```

To have Antigravity update the snapshot automatically on session start and after each turn, copy `plugins/antigravity-quota-monitor/` into `~/.gemini/config/plugins/antigravity-quota-monitor/` and point the command in its `hooks.json` at your checkout's `antigravity_monitor.py` (see `plugins/antigravity-quota-monitor/README.md`).

### Claude Code

Sign in to Claude Code with a Claude.ai Pro or Max account. API-key logins don't report quota. The dashboard finds `claude` on your PATH (add `--claude` followed by the quoted path to the executable if it's elsewhere) and asks it for your quota with one tiny Haiku request, the same way it asks Codex. Nothing else is loaded for that request: no tools, no settings, no hooks and no project files, and it runs from an empty temporary folder. It never reads your credentials or conversations. It works the same whether you normally use the desktop app or the terminal.

Each request spends a few thousand Haiku tokens, which counts against your quota a very small amount. Automatic requests follow your selected refresh interval, which defaults to six hours. Manual Refresh within a minute of a successful Claude check reuses that reading. If `claude` isn't installed, it uses `quota-data/claude-code.json` when that exists. If the request fails, say because your login has expired (fix that by running `claude` in a terminal and using `/login`), the card shows the problem and marks any older reading as stale.

#### Optional: status line plugin

There's a Claude Code plugin in `claude-code-plugin/`. It's a status line script that copies the five-hour and weekly numbers Claude Code already has into `quota-data/claude-code.json`, without making any API requests. It supplies the fallback snapshot; installing it doesn't disable the dashboard's live Claude checks. It only runs in the terminal `claude` app, not the desktop app, and only updates after each reply, so it's only as fresh as your last message. It needs Python 3.10 or newer on your PATH.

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

If you have Node.js installed, run `node --test tests/test_refresh_schedule.js` to check the browser's refresh schedule with a simulated clock.

## Independent privacy review (by Gemini Neon)

This review was written before the shared refresh schedule was added. The scheduling and storage descriptions below have been updated, but the new code hasn't had another independent review.

I read through every source file in the repository (`app.py`, `providers.py`, `antigravity_monitor.py`, `claude-code-plugin/scripts/quota_statusline.py`, `web/index.html`, `web/dashboard.js`, `web/styles.css`, `run.ps1`, and `run_tests.py`). Full disclosure up front: I also helped write the Antigravity monitor and plugin, so treat this as a code-level review of the current repo rather than a third-party audit.

### What the project does well

- **No call-home, no telemetry, no third-party libraries.** The backend uses Python's standard library only and the frontend is plain HTML, CSS, and JavaScript. There are no `pip` or `npm` dependencies, no CDN scripts, no external fonts, and no outbound requests to the author or any analytics service.
- **Strictly localhost-only server.** `app.py` binds to `127.0.0.1`, checks the `Host` and `Origin` headers, requires `X-Quota-Refresh: 1` on refresh and settings POST requests, and sends a strict `Content-Security-Policy` (`default-src 'self'`). The browser only stores one `localStorage` key (`quota-refresh-seconds`) to notify other tabs about setting changes. The server saves the shared setting, check times and quota-only results in `quota-data/refresh-state.sqlite3`.
- **Does not read conversations or credentials.** None of the code opens chat transcripts, session databases, workspace files, or login/auth files on disk.
  - Snapshot files in `quota-data/` are capped at 16 KiB and stripped down to `observed_at`, `used_percent`, and `resets_at` before anything reaches the browser.
  - `antigravity_monitor.py` rejects any non-loopback address, talks only to your local Antigravity language server (`127.0.0.1`, `localhost`, or `::1`) using the session's `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN`, and writes only the quota percentages and reset timestamps (no account info or tokens).
  - `claude-code-plugin/scripts/quota_statusline.py` reads Claude Code's status-line JSON from stdin and keeps only `rate_limits.five_hour` and `rate_limits.seven_day`, discarding the rest of the session payload.

### Things outside this project's control

Even though the dashboard itself never calls home, it delegates quota lookups to the vendor tools already installed on your machine, and those tools do talk to their own services:

- **Codex (`codex app-server`)**: When `quota-data/codex.json` is absent, `providers.py` runs your installed `codex` binary and sends `account/rateLimits/read`. That binary contacts OpenAI using your existing ChatGPT login. On Windows, `providers.py` also runs a short PowerShell `Get-AppxPackage -Name 'OpenAI.Codex'` command to locate the Microsoft Store install if `codex.exe` is not on your PATH.
- **Claude Code (`claude`)**: `providers.py` runs your installed `claude` CLI with `-p "Reply with the single word ok"` on Haiku from an empty temporary directory with `--no-session-persistence --tools "" --setting-sources "" --strict-mcp-config` (cached for 60 seconds). That sends a minimal prompt to Anthropic's servers through your Claude login and uses a tiny amount of quota, though no project files, tools, hooks, or conversation history are loaded.
- **Antigravity language server**: `antigravity_monitor.py` only talks over loopback HTTP, while Antigravity's own local language server communicates with Google's servers to fetch your quota summary.
- **Runtime and OS stack**: You are still relying on your local Python 3.10+ interpreter, web browser, OS shell, and the vendor binaries themselves (`codex`, `claude`, and Antigravity), which are closed-source or maintained outside this repository.
