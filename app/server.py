from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import threading
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
import urllib.error
import urllib.request
from urllib.parse import unquote, urlparse


APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
DATA_DIR = Path(os.environ.get("STOPLIGA_DATA_DIR", "/data"))
STATE_FILE = os.environ.get("STOPLIGA_STATE_FILE", "state.json")
GUARD_FILE = os.environ.get("STOPLIGA_BOOTSTRAP_GUARD_FILE", "bootstrap_guard.json")
FEED_URL = os.environ.get("STOPLIGA_STATUS_FEED_URL", "https://hayahora.futbol/estado/data.json")
FEED_TIMEOUT_SECONDS = float(os.environ.get("STOPLIGA_STATUS_FEED_TIMEOUT", "8"))
FEED_RETRIES = int(os.environ.get("STOPLIGA_STATUS_FEED_RETRIES", "3"))
FEED_CACHE_TTL_SECONDS = int(os.environ.get("STOPLIGA_STATUS_FEED_CACHE_TTL_SECONDS", "300"))
FEED_LOOKBACK_HOURS = int(os.environ.get("STOPLIGA_STATUS_HAYAHORA_LOOKBACK_HOURS", "24"))
FEED_ISP = os.environ.get("STOPLIGA_STATUS_HAYAHORA_ISP")
USER_AGENT = "stopliga-status-web/1.0"
FEED_MAX_BYTES = 16 * 1024 * 1024
# StopLiga persists the StaleFeedError message, but does not expose its type.
_STALE_FEED_ERROR = re.compile(
    r"Status feed is stale \(lastUpdate=[^,\s]+, age=[0-9]+s, limit=[0-9]+s\)\. Preserving remote state"
)
_FEED_COUNT_LOCK = threading.Lock()
_FEED_COUNT_CACHE: dict[str, Any] = {
    "count": None,
    "stored_at": None,
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def read_json_file(path: Path) -> tuple[dict[str, Any] | None, str | None, bool]:
    """Read and parse a JSON object file.

    Returns (payload, error_message, file_missing). file_missing is True only
    when the file does not exist, as opposed to existing but being unreadable
    or invalid, so callers can tell "absent" apart from "broken" without
    parsing the error message text.
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, f"{path.name} not found", True
    except OSError as exc:
        return None, f"unable to read {path.name}: {exc}", False
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"{path.name} is invalid JSON: {exc}", False
    if not isinstance(payload, dict):
        return None, f"{path.name} root is not an object", False
    return payload, None, False


def normalize_isp(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = " ".join(value.strip().casefold().split())
    return normalized or None


def parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def truthy_state(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "on", "blocked", "active", "enabled"}:
            return True
        if normalized in {"false", "0", "no", "off", "unblocked", "inactive", "disabled"}:
            return False
    return False


def canonicalize_ip(value: str) -> str:
    token = value.strip()
    if "/" in token:
        return str(ipaddress.ip_network(token, strict=False))
    return str(ipaddress.ip_address(token))


def hayahora_reference_time(payload: dict[str, Any]) -> datetime:
    parsed = parse_timestamp(payload.get("lastUpdate"))
    if parsed is not None:
        return parsed
    latest: datetime | None = None
    data = payload.get("data")
    if isinstance(data, list):
        for entry in data:
            if not isinstance(entry, dict):
                continue
            changes = entry.get("stateChanges")
            if not isinstance(changes, list):
                continue
            for change in changes:
                if not isinstance(change, dict):
                    continue
                timestamp = parse_timestamp(change.get("timestamp"))
                if timestamp is not None and (latest is None or timestamp > latest):
                    latest = timestamp
    return latest or utcnow()


def count_hayahora_destinations(payload: dict[str, Any]) -> int:
    if not isinstance(payload.get("data"), list):
        raise ValueError("unsupported payload")
    target_isp = normalize_isp(FEED_ISP)
    cutoff = hayahora_reference_time(payload).timestamp() - (FEED_LOOKBACK_HOURS * 3600)
    destinations: set[str] = set()
    for entry in payload["data"]:
        if not isinstance(entry, dict):
            continue
        if target_isp is not None and normalize_isp(entry.get("isp")) != target_isp:
            continue
        changes = entry.get("stateChanges")
        if not isinstance(changes, list) or not changes:
            continue
        latest = changes[-1]
        if not isinstance(latest, dict) or not truthy_state(latest.get("state")):
            continue
        timestamp = parse_timestamp(latest.get("timestamp"))
        if timestamp is None or timestamp.timestamp() < cutoff:
            continue
        ip_value = entry.get("ip")
        if not isinstance(ip_value, str) or not ip_value.strip():
            continue
        try:
            destinations.add(canonicalize_ip(ip_value))
        except ValueError:
            continue
    return len(destinations)


def cached_feed_destination_count(*, max_age_seconds: int | None = None) -> tuple[int | None, bool]:
    with _FEED_COUNT_LOCK:
        count = _FEED_COUNT_CACHE.get("count")
        stored_at = _FEED_COUNT_CACHE.get("stored_at")
    if not isinstance(count, int) or not isinstance(stored_at, datetime):
        return None, False
    if max_age_seconds is not None and (utcnow() - stored_at).total_seconds() > max_age_seconds:
        return None, False
    return count, True


def store_feed_destination_count(count: int) -> None:
    with _FEED_COUNT_LOCK:
        _FEED_COUNT_CACHE["count"] = count
        _FEED_COUNT_CACHE["stored_at"] = utcnow()


def fetch_feed_destination_count_once() -> int:
    request = urllib.request.Request(
        FEED_URL,
        headers={
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(request, timeout=FEED_TIMEOUT_SECONDS) as response:
        raw = response.read(FEED_MAX_BYTES + 1)
    if len(raw) > FEED_MAX_BYTES:
        raise ValueError("response exceeds 16 MiB")
    payload = json.loads(raw.decode("utf-8", errors="replace"))
    if not isinstance(payload, dict):
        raise ValueError("unsupported payload")
    return count_hayahora_destinations(payload)


def load_feed_destination_count() -> tuple[int | None, str | None, str | None, bool]:
    cached_count, has_fresh_cache = cached_feed_destination_count(max_age_seconds=FEED_CACHE_TTL_SECONDS)
    if has_fresh_cache:
        return cached_count, "hayahora_feed_cache", None, False

    last_error: Exception | None = None
    for _attempt in range(max(1, FEED_RETRIES)):
        try:
            count = fetch_feed_destination_count_once()
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            continue
        store_feed_destination_count(count)
        return count, "hayahora_feed", None, False

    cached_count, has_any_cache = cached_feed_destination_count()
    if has_any_cache:
        return cached_count, "hayahora_feed_cache", None, True
    return None, None, f"unable to refresh Hayahora count: {last_error}", False


def pick_int(payload: dict[str, Any], keys: tuple[str, ...]) -> int | None:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def pick_str(payload: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def derive_status(
    state: dict[str, Any] | None,
    guard: dict[str, Any] | None,
    errors: list[str],
    warnings: list[str],
) -> dict[str, Any]:
    state_payload = state or {}
    guard_payload = guard or {}
    last_attempt = parse_iso(state_payload.get("last_attempt_at"))
    last_success = parse_iso(state_payload.get("last_success_at"))
    now = utcnow()
    status = pick_str(state_payload, ("status",)) or "unknown"
    failure_count = pick_int(state_payload, ("consecutive_failures",)) or 0
    reconciliation_required = state_payload.get("reconciliation_required") is True
    last_error = state_payload.get("last_error")
    sync_reason = None
    if (
        status == "error"
        and not reconciliation_required
        and not state_payload.get("partial_failure")
        and not state_payload.get("last_error_stage")
        and isinstance(last_error, str)
        and _STALE_FEED_ERROR.fullmatch(last_error)
    ):
        sync_reason = "feed_stale"
    healthy = bool(
        state is not None
        and not errors
        and status in {"success", "dry_run"}
        and last_success is not None
        and failure_count == 0
        and not reconciliation_required
    )

    destination_count = pick_int(
        state_payload,
        (
            "desired_destinations",
            "destination_count",
            "destinations_count",
            "valid_count",
            "last_destination_count",
            "current_destinations",
        ),
    )
    current_destination_count = pick_int(state_payload, ("current_destinations", "last_current_destinations"))
    destination_count_source = "state" if destination_count is not None else None
    destination_count_stale = False
    if destination_count is None:
        feed_destination_count, feed_count_source, feed_count_error, feed_count_stale = load_feed_destination_count()
        if feed_destination_count is not None:
            destination_count = feed_destination_count
            destination_count_source = feed_count_source
            destination_count_stale = feed_count_stale
        elif feed_count_error:
            warnings.append(feed_count_error)

    return {
        "generated_at": now.isoformat(),
        "healthy": healthy,
        "errors": errors,
        "warnings": warnings,
        "state_present": state is not None,
        "guard_present": guard is not None,
        "derived": {
            "status": status,
            "sync_reason": sync_reason,
            "backend": pick_str(state_payload, ("last_backend",)),
            "route_name": pick_str(state_payload, ("route_name",)),
            "site": pick_str(state_payload, ("site",)),
            "run_mode": pick_str(state_payload, ("run_mode",)),
            "last_attempt_at": state_payload.get("last_attempt_at"),
            "last_success_at": state_payload.get("last_success_at"),
            "last_attempt_age_seconds": int((now - last_attempt).total_seconds()) if last_attempt else None,
            "last_success_age_seconds": int((now - last_success).total_seconds()) if last_success else None,
            "last_error": last_error,
            "last_mode": state_payload.get("last_mode"),
            "last_sync_id": state_payload.get("last_sync_id"),
            "last_route_id": state_payload.get("last_route_id"),
            "last_is_blocked": state_payload.get("last_is_blocked"),
            "changed": state_payload.get("changed"),
            "created": state_payload.get("created"),
            "dry_run": state_payload.get("dry_run"),
            "consecutive_failures": failure_count,
            "partial_failure": state_payload.get("partial_failure"),
            "reconciliation_required": reconciliation_required,
            "last_error_stage": state_payload.get("last_error_stage"),
            "rollback_attempted": state_payload.get("rollback_attempted"),
            "rollback_completed": state_payload.get("rollback_completed"),
            "feed_hash": state_payload.get("feed_hash"),
            "destinations_hash": state_payload.get("destinations_hash"),
            "destination_count": destination_count,
            "current_destination_count": current_destination_count,
            "destination_count_available": destination_count is not None,
            "destination_count_source": destination_count_source,
            "destination_count_stale": destination_count_stale,
            "destination_count_lookback_hours": FEED_LOOKBACK_HOURS,
            "destination_count_isp": FEED_ISP,
        },
    }


def load_status() -> dict[str, Any]:
    state, state_error, _state_missing = read_json_file(DATA_DIR / STATE_FILE)
    guard, guard_error, guard_missing = read_json_file(DATA_DIR / GUARD_FILE)
    # bootstrap_guard.json is optional: some valid StopLiga deployments never
    # write it, so a missing guard file only clears guard_present below, it
    # is not a system error. A guard file that exists but is unreadable or
    # invalid JSON is still a real error and must surface.
    errors = [error for error in (state_error, guard_error) if error and not (error is guard_error and guard_missing)]
    return derive_status(state, guard, errors, [])


class StatusHandler(BaseHTTPRequestHandler):
    server_version = "StopLigaStatus/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        return

    def send_bytes(self, body: bytes, content_type: str, status: HTTPStatus = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=True, sort_keys=True).encode("utf-8")
        self.send_bytes(body, "application/json; charset=utf-8", status=status)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/status":
            self.send_json(load_status())
            return
        if parsed.path == "/healthz":
            status = load_status()
            code = HTTPStatus.OK if status["state_present"] else HTTPStatus.SERVICE_UNAVAILABLE
            self.send_json({"ok": status["state_present"], "healthy": status["healthy"]}, status=code)
            return
        self.serve_static(parsed.path)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def serve_static(self, request_path: str) -> None:
        relative = "index.html" if request_path in {"", "/"} else unquote(request_path.lstrip("/"))
        path = (STATIC_DIR / relative).resolve()
        try:
            path.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        suffix = path.suffix.lower()
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
        }.get(suffix, "application/octet-stream")
        self.send_bytes(path.read_bytes(), content_type)


def healthcheck() -> int:
    """Verify the HTTP server is actually serving and state.json is valid.

    Hits the real /healthz endpoint instead of just checking that state.json
    exists on disk, so a corrupt state.json or a hung server correctly fails
    the container healthcheck instead of reporting a false "healthy".
    """
    port = int(os.environ.get("STOPLIGA_STATUS_PORT", "8080"))
    url = f"http://127.0.0.1:{port}/healthz"
    try:
        with urllib.request.urlopen(url, timeout=3) as response:  # noqa: S310
            if response.status != HTTPStatus.OK:
                return 1
            payload = json.loads(response.read())
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return 1
    return 0 if payload.get("ok") else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--healthcheck", action="store_true")
    args = parser.parse_args()
    if args.healthcheck:
        return healthcheck()
    host = os.environ.get("STOPLIGA_STATUS_HOST", "0.0.0.0")
    port = int(os.environ.get("STOPLIGA_STATUS_PORT", "8080"))
    server = ThreadingHTTPServer((host, port), StatusHandler)
    print(f"stopliga-status-web listening on http://{host}:{port}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
