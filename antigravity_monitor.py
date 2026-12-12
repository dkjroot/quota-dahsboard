"""Antigravity quota provider plugin and CLI collector for Quota Dashboard."""

import argparse
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

from providers import SourceError
from refresh_schedule import schedule


ROOT = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = ROOT / "quota-data"
SNAPSHOT_NAME = "antigravity.json"
MAX_SNAPSHOT_BYTES = 16_384
MAX_CLI_OUTPUT = 2_097_152
QUOTA_SUMMARY_RPC_PATH = "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary"
USER_STATUS_RPC_PATH = "/exa.language_server_pb.LanguageServerService/GetUserStatus"
RPC_PATH = QUOTA_SUMMARY_RPC_PATH

SUMMARY_WINDOWS = {"5h": "five_hour", "weekly": "weekly"}
CLOCK_SKEW_SECONDS = 300
FIVE_HOUR_MAX_SECONDS = 5 * 3600 + CLOCK_SKEW_SECONDS
WEEKLY_MAX_SECONDS = 7 * 86400 + 3600
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


class MonitorError(Exception):
    """A safe, user-facing collection error without private source data."""


class UnsupportedEndpointError(MonitorError):
    """Raised when the local language server does not implement an RPC."""


def parse_ls_address(address):
    if not address or not isinstance(address, str):
        raise MonitorError("ANTIGRAVITY_LS_ADDRESS is not set.")
    candidate = address.strip()
    if "://" not in candidate:
        candidate = f"http://{candidate}"
    parsed = urlsplit(candidate)
    if parsed.scheme != "http" or parsed.hostname not in LOOPBACK_HOSTS or parsed.port is None:
        raise MonitorError("Antigravity language server address must be a local HTTP host:port.")
    return parsed.hostname, parsed.port


def parse_iso_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    ts = int(dt.timestamp())
    return ts if 0 < ts <= 253402300799 else None


def remaining_to_used_percent(remaining_fraction):
    if (
        type(remaining_fraction) not in (int, float)
        or not math.isfinite(remaining_fraction)
        or not 0.0 <= remaining_fraction <= 1.0
    ):
        return None
    used = round((1.0 - float(remaining_fraction)) * 100.0, 1)
    if used <= 0.0:
        return 0
    if used >= 100.0:
        return 100
    return int(used) if used.is_integer() else used


def classify_window(resets_at, observed_at):
    if resets_at is None:
        return None
    delta = resets_at - observed_at
    if -CLOCK_SKEW_SECONDS <= delta <= FIVE_HOUR_MAX_SECONDS:
        return "five_hour"
    if FIVE_HOUR_MAX_SECONDS < delta <= WEEKLY_MAX_SECONDS:
        return "weekly"
    return None


def matches_text_filter(values, model_filter):
    if not model_filter:
        return True
    needle = model_filter.lower()
    return any(isinstance(value, str) and needle in value.lower() for value in values)


def pick_stricter(current, candidate):
    if current is None:
        return candidate
    if candidate["used_percent"] > current["used_percent"]:
        return candidate
    if candidate["used_percent"] == current["used_percent"]:
        cur_reset = current["resets_at"]
        cand_reset = candidate["resets_at"]
        if cur_reset is None or (cand_reset is not None and cand_reset < cur_reset):
            return candidate
    return current


def extract_summary_groups(payload):
    if not isinstance(payload, dict):
        return None
    command = payload.get("command")
    if isinstance(command, dict):
        data = command.get("data")
        if isinstance(data, dict) and isinstance(data.get("groups"), list):
            return data["groups"]
    response = payload.get("response")
    if isinstance(response, dict) and isinstance(response.get("groups"), list):
        return response["groups"]
    if isinstance(payload.get("groups"), list):
        return payload["groups"]
    return None


def normalize_quota_summary(payload, observed_at=None, model_filter=None):
    now = int(time.time()) if observed_at is None else int(observed_at)
    if now <= 0:
        raise MonitorError("Invalid observation timestamp.")

    groups = extract_summary_groups(payload)
    if groups is None:
        raise MonitorError("Antigravity quota summary is unavailable.")

    windows = {"five_hour": None, "weekly": None}
    for group in groups:
        if not isinstance(group, dict):
            continue
        group_labels = (group.get("displayName"), group.get("display_name"), group.get("description"))
        buckets = group.get("buckets")
        if not isinstance(buckets, list):
            continue
        for bucket in buckets:
            if not isinstance(bucket, dict):
                continue
            bucket_labels = (
                *group_labels,
                bucket.get("id"),
                bucket.get("bucketId"),
                bucket.get("displayName"),
                bucket.get("display_name"),
                bucket.get("description"),
            )
            if not matches_text_filter(bucket_labels, model_filter):
                continue
            raw_window = bucket.get("window")
            window_name = SUMMARY_WINDOWS.get(raw_window.lower()) if isinstance(raw_window, str) else None
            if window_name is None:
                continue
            remaining = bucket.get("remaining_fraction")
            if remaining is None:
                remaining = bucket.get("remainingFraction")
            used_percent = remaining_to_used_percent(remaining)
            if used_percent is None:
                continue
            reset_raw = bucket.get("reset_time")
            if reset_raw is None:
                reset_raw = bucket.get("resetTime")
            resets_at = parse_iso_timestamp(reset_raw)
            candidate = {"used_percent": used_percent, "resets_at": resets_at}
            windows[window_name] = pick_stricter(windows[window_name], candidate)

    return {"observed_at": now, "windows": windows}


def normalize_user_status(payload, observed_at=None, model_filter=None):
    now = int(time.time()) if observed_at is None else int(observed_at)
    if now <= 0:
        raise MonitorError("Invalid observation timestamp.")

    user_status = payload.get("userStatus")
    if not isinstance(user_status, dict):
        raise MonitorError("Antigravity user status is unavailable.")
    cascade = user_status.get("cascadeModelConfigData")
    configs = cascade.get("clientModelConfigs") if isinstance(cascade, dict) else None
    if not isinstance(configs, list):
        raise MonitorError("Antigravity model quota data is unavailable.")

    windows = {"five_hour": None, "weekly": None}
    for entry in configs:
        if not isinstance(entry, dict):
            continue
        if not matches_text_filter((entry.get("label"), entry.get("modelId")), model_filter):
            continue
        quota_info = entry.get("quotaInfo")
        if not isinstance(quota_info, dict):
            continue
        used_percent = remaining_to_used_percent(quota_info.get("remainingFraction"))
        if used_percent is None:
            continue
        resets_at = parse_iso_timestamp(quota_info.get("resetTime"))
        window_name = classify_window(resets_at, now)
        if window_name is None:
            continue
        candidate = {"used_percent": used_percent, "resets_at": resets_at}
        windows[window_name] = pick_stricter(windows[window_name], candidate)

    return {"observed_at": now, "windows": windows}


def normalize_antigravity(payload, observed_at=None, model_filter=None):
    if not isinstance(payload, dict):
        raise MonitorError("Antigravity returned an unexpected response.")
    if extract_summary_groups(payload) is not None:
        return normalize_quota_summary(payload, observed_at=observed_at, model_filter=model_filter)
    if "userStatus" in payload:
        return normalize_user_status(payload, observed_at=observed_at, model_filter=model_filter)
    raise MonitorError("Antigravity quota data is unavailable.")


def find_agy(executable=None):
    if executable:
        return str(executable)
    if os.name == "nt":
        found = shutil.which("agy.exe") or shutil.which("agy")
        if found:
            return found
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidate = Path(local_app_data) / "agy" / "bin" / "agy.exe"
            if candidate.is_file():
                return str(candidate)
        return None
    found = shutil.which("agy")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "agy"
    return str(candidate) if candidate.is_file() else None


def antigravity_snapshot(executable=None, model_filter=None, timeout=30):
    """Ask the Antigravity CLI (`agy usage --json`) for quota.

    Returns None when the CLI is not installed.
    """
    binary = find_agy(executable)
    if not binary:
        return None
    launch_options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        with tempfile.TemporaryDirectory() as empty_directory:
            result = subprocess.run(
                [binary, "usage", "--json"],
                cwd=empty_directory,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                **launch_options,
            )
        if result.returncode != 0:
            raise SourceError("Antigravity CLI did not report quota. Check your agy login and connection.")
        payload = json.loads(result.stdout[:MAX_CLI_OUTPUT].decode("utf-8", "replace"))
        return normalize_antigravity(payload, model_filter=model_filter)
    except subprocess.TimeoutExpired:
        raise SourceError("The Antigravity quota request timed out.") from None
    except SourceError:
        raise
    except (MonitorError, OSError, ValueError, TypeError, KeyError, AttributeError):
        raise SourceError("Could not read quota data from the Antigravity CLI.") from None


def post_ls_rpc(ls_address, csrf_token, rpc_path, timeout=5.0):
    host, port = parse_ls_address(ls_address)
    if not csrf_token or not isinstance(csrf_token, str):
        raise MonitorError("ANTIGRAVITY_CSRF_TOKEN is not set.")

    connection = HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request(
            "POST",
            rpc_path,
            body=b"{}",
            headers={
                "Content-Type": "application/json",
                "x-codeium-csrf-token": csrf_token,
            },
        )
        response = connection.getresponse()
        body = response.read(2_097_152)
        if response.status in (404, 501):
            raise UnsupportedEndpointError(f"Antigravity endpoint not available (HTTP {response.status}).")
        if response.status != 200:
            raise MonitorError(f"Antigravity language server returned HTTP {response.status}.")
        return json.loads(body.decode("utf-8"))
    except UnsupportedEndpointError:
        raise
    except (OSError, HTTPException, UnicodeDecodeError, ValueError):
        raise MonitorError("Could not read quota data from the local Antigravity language server.") from None
    finally:
        connection.close()


def fetch_quota_payload(ls_address, csrf_token, timeout=5.0):
    try:
        return post_ls_rpc(ls_address, csrf_token, QUOTA_SUMMARY_RPC_PATH, timeout=timeout)
    except UnsupportedEndpointError:
        return post_ls_rpc(ls_address, csrf_token, USER_STATUS_RPC_PATH, timeout=timeout)


def write_snapshot(data_dir, snapshot, filename=SNAPSHOT_NAME):
    target_dir = Path(data_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    encoded = (json.dumps(snapshot, separators=(",", ":")) + "\n").encode("utf-8")
    if len(encoded) > MAX_SNAPSHOT_BYTES:
        raise MonitorError("Quota snapshot exceeds the 16 KiB limit.")

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target_dir,
            prefix=".antigravity.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(encoded)
            handle.flush()
        os.replace(tmp_path, target_dir / filename)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def collect_once(data_dir, ls_address=None, csrf_token=None, model_filter=None, timeout=5.0, agy=None):
    address = ls_address if ls_address is not None else os.environ.get("ANTIGRAVITY_LS_ADDRESS")
    token = csrf_token if csrf_token is not None else os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
    if agy is not None or (not address and not token):
        try:
            snapshot = antigravity_snapshot(agy, model_filter=model_filter, timeout=max(timeout, 30.0))
        except SourceError as error:
            raise MonitorError(str(error)) from None
        if snapshot is None:
            raise MonitorError("ANTIGRAVITY_LS_ADDRESS is not set and the agy CLI was not found.")
    else:
        payload = fetch_quota_payload(address, token, timeout=timeout)
        snapshot = normalize_antigravity(payload, model_filter=model_filter)
    write_snapshot(data_dir, snapshot)
    return snapshot


def collect_scheduled(data_dir, **kwargs):
    """Hooks and polling share the dashboard policy, including failed attempts."""
    error = None
    result = None
    try:
        with schedule(data_dir, timeout=0) as state:
            if not state.due("antigravity-attempt"):
                return
            try:
                result = collect_once(data_dir, **kwargs)
            except (MonitorError, OSError) as caught:
                error = caught
            state.put("antigravity-attempt", time.time())
    except sqlite3.OperationalError:
        return  # Another check holds the lock; the next hook can try again.
    if error:
        raise error
    return result


def run_hook(data_dir, ls_address=None, csrf_token=None, model_filter=None, timeout=3.0):
    try:
        if not sys.stdin.isatty():
            sys.stdin.read(1_048_576)
    except OSError:
        pass
    try:
        collect_scheduled(
            data_dir,
            ls_address=ls_address,
            csrf_token=csrf_token,
            model_filter=model_filter,
            timeout=min(timeout, 3.0),
        )
    except (MonitorError, OSError):
        pass
    print("{}", flush=True)
    return 0


def default_data_dir():
    configured = os.environ.get("QUOTA_DASHBOARD_DATA_DIR")
    return Path(configured) if configured else DEFAULT_DATA_DIR


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="directory where antigravity.json is written (defaults to QUOTA_DASHBOARD_DATA_DIR or ./quota-data)",
    )
    parser.add_argument(
        "--agy",
        default=None,
        help="path to the Antigravity CLI (agy) executable",
    )
    parser.add_argument(
        "--ls-address",
        default=None,
        help="local Antigravity language server host:port (defaults to ANTIGRAVITY_LS_ADDRESS)",
    )
    parser.add_argument(
        "--csrf-token",
        default=None,
        help="Antigravity language server CSRF token (defaults to ANTIGRAVITY_CSRF_TOKEN)",
    )
    parser.add_argument(
        "--model-filter",
        default=None,
        help="optional case-insensitive substring to filter model pools (e.g. gemini or claude)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=None,
        help="poll every N seconds until interrupted (default: run once)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        help="request timeout in seconds (default: 5.0)",
    )
    parser.add_argument(
        "--hook",
        action="store_true",
        help="run in Antigravity lifecycle hook mode (always outputs {} and exits 0)",
    )
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    data_dir = args.data_dir if args.data_dir is not None else default_data_dir()
    if args.hook:
        return run_hook(
            data_dir,
            ls_address=args.ls_address,
            csrf_token=args.csrf_token,
            model_filter=args.model_filter,
            timeout=args.timeout,
        )

    if args.interval is not None:
        if not math.isfinite(args.interval) or args.interval <= 0:
            print("Interval must be a positive number of seconds.", file=sys.stderr)
            return 2
        try:
            while True:
                try:
                    collect_scheduled(
                        data_dir,
                        ls_address=args.ls_address,
                        csrf_token=args.csrf_token,
                        model_filter=args.model_filter,
                        timeout=args.timeout,
                        agy=args.agy,
                    )
                except (MonitorError, OSError) as error:
                    print(f"Antigravity quota collection failed: {error}", file=sys.stderr, flush=True)
                time.sleep(args.interval)
        except KeyboardInterrupt:
            return 0

    try:
        collect_once(
            data_dir,
            ls_address=args.ls_address,
            csrf_token=args.csrf_token,
            model_filter=args.model_filter,
            timeout=args.timeout,
            agy=args.agy,
        )
    except (MonitorError, OSError) as error:
        print(f"Antigravity quota collection failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
