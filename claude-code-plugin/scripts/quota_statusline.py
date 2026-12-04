"""Claude Code status line command that publishes quota for the dashboard.

Claude Code pipes a JSON session report to a status line command on stdin. For
Claude.ai subscribers it includes `rate_limits` with the five-hour and
seven-day windows. This script copies only those numbers into the dashboard's
`claude-code.json` snapshot and prints a short status line.

It uses the standard library only, so it also runs from the plugin cache.
"""

import argparse
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time


WINDOWS = {"five_hour": "five_hour", "seven_day": "weekly"}
MAX_INPUT_BYTES = 1_048_576


def clean_window(entry):
    """Return a dashboard window, or None if the entry has no usable reading."""
    if not isinstance(entry, dict):
        return None
    used = entry.get("used_percentage")
    if type(used) not in (int, float) or not math.isfinite(used) or not 0 <= used <= 100:
        return None
    reset = entry.get("resets_at")
    if type(reset) is float and reset.is_integer():
        reset = int(reset)
    if type(reset) is not int or not 0 < reset <= 253402300799:
        reset = None
    return {"used_percent": used, "resets_at": reset}


def build_snapshot(report, now=None):
    """Extract the quota snapshot from a status line report, or None if absent."""
    limits = report.get("rate_limits") if isinstance(report, dict) else None
    if not isinstance(limits, dict):
        return None
    windows = {name: clean_window(limits.get(source)) for source, name in WINDOWS.items()}
    if not any(windows.values()):
        return None
    return {"observed_at": int(now if now is not None else time.time()), "windows": windows}


def write_snapshot(data_dir, snapshot):
    """Publish the snapshot by replacing the destination once the write completes."""
    data_dir.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=data_dir, prefix=".claude-code-", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as target:
            json.dump(snapshot, target)
        os.replace(temporary, data_dir / "claude-code.json")
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def format_line(snapshot):
    if snapshot is None:
        return "quota: waiting"
    parts = []
    for label, name in (("5h", "five_hour"), ("wk", "weekly")):
        window = snapshot["windows"][name]
        parts.append(f"{label} {window['used_percent']:.0f}%" if window else f"{label} --")
    return " | ".join(parts)


def main(argv=None, stdin=None, stdout=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir", type=Path,
        default=Path(os.environ["QUOTA_DASHBOARD_DATA_DIR"]) if os.environ.get("QUOTA_DASHBOARD_DATA_DIR") else None,
        help="the dashboard's quota-data directory",
    )
    parser.add_argument("--quiet", action="store_true", help="print nothing for the status line")
    args = parser.parse_args(argv)
    if args.data_dir is None:
        parser.error("--data-dir or QUOTA_DASHBOARD_DATA_DIR is required")

    source = stdin or sys.stdin.buffer
    try:
        report = json.loads(source.read(MAX_INPUT_BYTES + 1)[:MAX_INPUT_BYTES])
    except ValueError:
        report = None

    snapshot = build_snapshot(report)
    if snapshot is not None:
        try:
            write_snapshot(args.data_dir, snapshot)
        except OSError:
            pass  # A status line must never break Claude Code over a failed write.
    if not args.quiet:
        print(format_line(snapshot), file=stdout or sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
