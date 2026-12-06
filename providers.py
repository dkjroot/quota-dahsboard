"""Quota-only sources for the dashboard."""

import json
import math
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import subprocess
import tempfile
from threading import Thread
import time


WINDOWS = {300: "five_hour", 10080: "weekly"}
MAX_SNAPSHOT_BYTES = 16_384
CODEX_DESKTOP_LOOKUP = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Get-AppxPackage -Name 'OpenAI.Codex' |
    Sort-Object Version -Descending |
    ForEach-Object {
        if ($_.InstallLocation) {
            $cli = Join-Path $_.InstallLocation 'app\resources\codex.exe'
            if (Test-Path -LiteralPath $cli -PathType Leaf) { $cli }
        }
    } |
    Select-Object -First 1
"""


class SourceError(Exception):
    """A fixed, user-facing message without source data."""


def timestamp(value):
    return type(value) is int and 0 < value <= 253402300799


def quota_window(used, reset):
    if type(used) not in (int, float) or not 0 <= used <= 100 or not math.isfinite(used):
        raise ValueError("Invalid usage percentage")
    if reset is not None and not timestamp(reset):
        raise ValueError("Invalid reset timestamp")
    return {"used_percent": used, "resets_at": reset}


def read_snapshot(path):
    with path.open("rb") as source:
        data = source.read(MAX_SNAPSHOT_BYTES + 1)
    try:
        if len(data) > MAX_SNAPSHOT_BYTES:
            raise ValueError("Snapshot too large")
        report = json.loads(data)
        if not timestamp(report["observed_at"]):
            raise ValueError("Invalid observation timestamp")
        windows = {}
        for name in WINDOWS.values():
            window = report["windows"].get(name)
            windows[name] = (
                quota_window(window["used_percent"], window.get("resets_at"))
                if window is not None else None
            )
        return {"observed_at": report["observed_at"], "windows": windows}
    except (ValueError, TypeError, KeyError, AttributeError):
        raise SourceError("The local snapshot has an invalid format.") from None


def read_source(data_dir, service, fallback=None):
    try:
        return read_snapshot(data_dir / f"{service}.json")
    except FileNotFoundError:
        return fallback() if fallback else None
    except OSError:
        raise SourceError("The local snapshot could not be read.") from None


def normalize_codex(result):
    buckets = result.get("rateLimitsByLimitId") or {}
    limits = buckets.get("codex")
    if limits is None:
        legacy = result.get("rateLimits") or {}
        limits = legacy if legacy.get("limitId") in (None, "codex") else {}

    windows = dict.fromkeys(WINDOWS.values())
    for field in ("primary", "secondary"):
        entry = limits.get(field)
        if isinstance(entry, dict):
            duration = entry.get("windowDurationMins")
            if type(duration) is int and duration in WINDOWS:
                windows[WINDOWS[duration]] = quota_window(entry["usedPercent"], entry.get("resetsAt"))
    return {"observed_at": int(time.time()), "windows": windows}


def receive_responses(pipe, responses):
    with pipe:
        while line := pipe.readline(1_048_576):
            if not line.endswith(b"\n"):
                break
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and "method" not in message and message.get("id") in (1, 2):
                responses.put(message)
    responses.put(None)


def request_limits(command, timeout=12):
    responses = Queue()
    deadline = time.monotonic() + timeout
    launch_options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, **launch_options,
    ) as process:
        reader = Thread(target=receive_responses, args=(process.stdout, responses), daemon=True)
        reader.start()

        def send(message):
            process.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
            process.stdin.flush()

        def receive(request_id):
            response = responses.get(timeout=max(0, deadline - time.monotonic()))
            if response is None or response["id"] != request_id or "result" not in response:
                raise SourceError("Codex could not return quota data. Check your ChatGPT login and connection.")
            return response["result"]

        try:
            send({"id": 1, "method": "initialize", "params": {
                "clientInfo": {"name": "quota_dashboard", "title": "Quota Dashboard", "version": "1.0.0"},
            }})
            receive(1)
            send({"method": "initialized"})
            send({"id": 2, "method": "account/rateLimits/read"})
            return receive(2)
        except Empty:
            raise SourceError("The Codex quota request timed out.") from None
        finally:
            process.kill()
            process.wait()
            reader.join(timeout=1)


def find_windows_codex_desktop():
    windows_root = os.environ.get("SystemRoot")
    if not windows_root:
        return None
    powershell = Path(windows_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        result = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", CODEX_DESKTOP_LOOKUP],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=True, encoding="utf-8-sig", timeout=5, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return result.stdout.strip() or None


CLAUDE_WINDOWS = {"five_hour": "five_hour", "seven_day": "weekly"}
CLAUDE_COMMAND = [
    "-p", "Reply with the single word ok", "--output-format", "stream-json", "--verbose",
    "--model", "haiku", "--no-session-persistence", "--tools", "", "--setting-sources", "",
    "--strict-mcp-config",
]
MAX_CLAUDE_OUTPUT = 1_048_576


def normalize_claude(output):
    """Read the quota windows from the CLI's stream-json rate limit event."""
    windows = None
    signed_out = False
    for line in output.splitlines():
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict):
            continue
        if message.get("type") == "result" and message.get("is_error"):
            text = str(message.get("result", "")).lower()
            signed_out = signed_out or "authenticate" in text or "oauth" in text or "/login" in text
        try:
            info = message["rate_limit_info"]["unifiedWindows"]
        except (TypeError, KeyError):
            continue
        if message.get("type") == "rate_limit_event" and isinstance(info, dict):
            windows = info
    if windows is None:
        if signed_out:
            raise SourceError("Claude Code needs you to sign in again. Run claude in a terminal and use /login.")
        raise SourceError("Claude Code did not report quota. Check that you are signed in with a Claude.ai plan.")

    result = dict.fromkeys(CLAUDE_WINDOWS.values())
    for source, name in CLAUDE_WINDOWS.items():
        entry = windows.get(source)
        if isinstance(entry, dict) and type(entry.get("utilization")) in (int, float):
            result[name] = quota_window(round(entry["utilization"] * 100, 2), entry.get("resetsAt"))
    return {"observed_at": int(time.time()), "windows": result}


def claude_snapshot(executable, timeout=60):
    """Ask the Claude Code CLI for quota with one minimal Haiku request.

    Returns None when the CLI is not installed.
    """
    executable = executable or shutil.which("claude")
    if not executable:
        return None
    launch_options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        with tempfile.TemporaryDirectory() as empty_directory:
            result = subprocess.run(
                [executable, *CLAUDE_COMMAND], cwd=empty_directory, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, **launch_options,
            )
        return normalize_claude(result.stdout[:MAX_CLAUDE_OUTPUT].decode("utf-8", "replace"))
    except subprocess.TimeoutExpired:
        raise SourceError("The Claude Code quota request timed out.") from None
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise SourceError("Could not read quota data from the Claude Code CLI.") from None


def codex_snapshot(executable):
    if executable is None:
        if os.name == "nt":
            executable = shutil.which("codex.exe") or find_windows_codex_desktop()
        else:
            executable = shutil.which("codex")
    if not executable:
        raise SourceError("Install the Codex CLI or set its path with --codex.")
    if os.name == "nt" and Path(executable).suffix.lower() != ".exe":
        raise SourceError("Use --codex with the path to the native codex.exe.")
    try:
        result = request_limits([executable, "app-server"])
        return normalize_codex(result)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise SourceError("Could not read quota data from the Codex CLI.") from None
