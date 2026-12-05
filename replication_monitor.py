#!/usr/bin/env python3
"""Read-only OCI Block Volume replica inventory and initial-sync observer.

Python 3.10+ standard library; live scans require the official OCI CLI.
No create, update, activate, delete, or IAM operation is implemented.
"""
from __future__ import annotations

import argparse
import copy
import csv
import html
import io
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

VERSION = "1.0.2"
SCHEMA_VERSION = 1
UTC = timezone.utc
AUTH_MODES = {"auto", "api_key", "instance_principal", "security_token", "resource_principal", "instance_obo_user", "oke_workload_identity"}


class MonitorError(Exception):
    pass


class ScanError(MonitorError):
    def __init__(self, code, message, retryable=False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def utcnow():
    return datetime.now(UTC)


def stamp(value):
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def parse_time(value):
    if not isinstance(value, str):
        raise MonitorError("Timestamp must be an RFC3339 string with a timezone")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MonitorError("Invalid RFC3339 timestamp") from exc
    if result.tzinfo is None:
        raise MonitorError("Timestamp must include a timezone")
    return result.astimezone(UTC)


def number(value, name, minimum, maximum):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not minimum <= value <= maximum:
        raise MonitorError(f"{name} must be between {minimum} and {maximum}")
    return value


def scope_key(scope):
    return "|".join((scope["region"], scope["compartment_id"], scope.get("availability_domain", "*")))


def load_config(path):
    path = Path(path).resolve()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MonitorError("Cannot read configuration JSON") from exc
    if not isinstance(raw, dict):
        raise MonitorError("Configuration must be an object")
    allowed = {"scopes", "data_directory", "poll_seconds", "stale_after_seconds", "initial_sync_warning_seconds", "auth", "profile", "oci_config_file", "cli_timeout_seconds", "max_retries", "page_size"}
    if set(raw) - allowed:
        raise MonitorError("Unknown configuration keys: " + ", ".join(sorted(set(raw) - allowed)))
    cfg = {"poll_seconds": 60, "stale_after_seconds": 1800, "initial_sync_warning_seconds": 7200,
           "auth": "auto", "profile": None, "oci_config_file": None, "cli_timeout_seconds": 60,
           "max_retries": 2, "page_size": 100, "data_directory": "./data", **raw}
    for key, low, high in (("poll_seconds", 10, 86400), ("stale_after_seconds", 1, 31536000),
                           ("initial_sync_warning_seconds", 1, 31536000), ("cli_timeout_seconds", 1, 600),
                           ("max_retries", 0, 5), ("page_size", 1, 1000)):
        number(cfg[key], key, low, high)
        if key in {"max_retries", "page_size"} and not isinstance(cfg[key], int):
            raise MonitorError(f"{key} must be an integer")
    if not isinstance(cfg["auth"], str) or cfg["auth"] not in AUTH_MODES:
        raise MonitorError("Unsupported auth mode")
    for key in ("profile", "oci_config_file"):
        if cfg[key] is not None and (not isinstance(cfg[key], str) or not cfg[key].strip()):
            raise MonitorError(f"{key} must be null or a nonempty string")
    scopes = cfg.get("scopes")
    if not isinstance(scopes, list) or not scopes:
        raise MonitorError("Provide at least one destination region/compartment in scopes")
    seen = []
    for scope in scopes:
        if not isinstance(scope, dict) or set(scope) - {"region", "compartment_id", "availability_domain", "replica_ids"}:
            raise MonitorError("Invalid scope fields")
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+", str(scope.get("region", ""))):
            raise MonitorError("Each scope needs a valid OCI region identifier")
        cid = scope.get("compartment_id", "")
        if not isinstance(cid, str) or not cid.startswith(("ocid1.compartment.", "ocid1.tenancy.")) or "<" in cid:
            raise MonitorError("Replace compartment_id with an actual compartment or tenancy OCID")
        if "availability_domain" in scope and (not isinstance(scope["availability_domain"], str) or not scope["availability_domain"].strip()):
            raise MonitorError("Omit availability_domain or supply its nonempty name")
        if "replica_ids" in scope and (not isinstance(scope["replica_ids"], list) or not scope["replica_ids"] or
                                      any(not isinstance(x, str) or not x.startswith("ocid1.blockvolumereplica.") for x in scope["replica_ids"])):
            raise MonitorError("replica_ids must be a nonempty list of block-volume-replica OCIDs")
        for prior in seen:
            if prior["region"] == scope["region"] and prior["compartment_id"] == cid and (
                    not prior.get("availability_domain") or not scope.get("availability_domain") or
                    prior["availability_domain"] == scope["availability_domain"]):
                raise MonitorError("Scopes overlap; use one scope per region/compartment, or distinct availability domains")
        seen.append(scope)
    if not isinstance(cfg["data_directory"], str) or not cfg["data_directory"].strip():
        raise MonitorError("data_directory must be a nonempty path")
    data = Path(cfg["data_directory"]).expanduser()
    cfg["data_directory"] = str((path.parent / data).resolve())
    if cfg["oci_config_file"]:
        cfg["oci_config_file"] = str((path.parent / Path(cfg["oci_config_file"]).expanduser()).resolve())
    return cfg


def empty_state():
    return {"schema_version": SCHEMA_VERSION, "tool_version": VERSION, "last_scan_finished_at": None,
            "last_scan_ok": False, "scopes": {}, "replicas": {}}


def read_state(path):
    if not path.exists():
        return empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state["schema_version"] != SCHEMA_VERSION or not isinstance(state["replicas"], dict) or not isinstance(state["scopes"], dict):
            raise ValueError("schema")
        for rid, row in state["replicas"].items():
            if not isinstance(row, dict) or row["replica_id"] != rid:
                raise ValueError("replica")
            required = {"scope", "region", "compartment_id", "display_name", "lifecycle_state", "telemetry_status",
                        "last_sync_at", "total_transferred_gb", "initial_sync_elapsed_lower_seconds",
                        "initial_sync_elapsed_upper_seconds", "last_provisioning_observed_at", "first_available_observed_at"}
            if not required <= row.keys():
                raise ValueError("missing replica fields")
            parse_time(row["created_at"])
            parse_time(row["first_seen_at"])
            parse_time(row["last_seen_at"])
            for key in ("last_provisioning_observed_at", "first_available_observed_at", "last_sync_at"):
                if row.get(key):
                    parse_time(row[key])
            if row["initial_sync_tracking"] not in {"tracking", "observed", "unknown_preexisting", "unknown_first_state", "incomplete"}:
                raise ValueError("tracking")
            if row["initial_sync_tracking"] == "observed":
                if not row["first_available_observed_at"] or not row["last_provisioning_observed_at"]:
                    raise ValueError("missing completion observations")
                lower, upper = row["initial_sync_elapsed_lower_seconds"], row["initial_sync_elapsed_upper_seconds"]
                number(lower, "lower observation bound", 0, 10 ** 18)
                number(upper, "upper observation bound", lower, 10 ** 18)
            completion_total = row.get("transferred_gb_at_initial_completion")
            if completion_total is not None:
                number(completion_total, "transferred GB at initial completion", 0, 10 ** 18)
                if row["initial_sync_tracking"] != "observed":
                    raise ValueError("completion counter without captured completion")
        return state
    except (OSError, ValueError, KeyError, TypeError, MonitorError) as exc:
        raise MonitorError("Checkpoint is unreadable or incompatible; restore a backup. It was not reset or overwritten.") from exc


@contextmanager
def exclusive_lock(directory):
    """OS releases the advisory lock after a crash; no stale lock-file deletion."""
    path = directory / ".monitor.lock"
    handle = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise MonitorError("Another monitor holds the data-directory lock") from exc
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise MonitorError("Another monitor holds the data-directory lock") from exc
        yield
    finally:
        handle.close()


def atomic_write(path, text):
    fd, tmp = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def cli_error(stderr):
    """Keep diagnostic identifiers; never echo raw CLI output or auth material."""
    start, end = stderr.find("{"), stderr.rfind("}")
    try:
        payload = json.loads(stderr[start:end + 1])
        status = payload.get("status")
        if isinstance(status, int):
            code = str(payload.get("code", "OCIError"))
            safe_code = re.sub(r"[^A-Za-z0-9_]", "", code)[:80]
            return ScanError(safe_code, f"OCI request failed: HTTP {status} ({safe_code})", status == 429 or 500 <= status <= 599)
    except (ValueError, TypeError, AttributeError):
        pass
    return ScanError("CLI_ERROR", "OCI CLI failed; verify authentication, profile, IAM policy, and CLI installation")


class CliClient:
    def __init__(self, cfg, runner=subprocess.run, sleeper=time.sleep):
        self.cfg, self.runner, self.sleeper = cfg, runner, sleeper
        self.executable = shutil.which("oci")
        if not self.executable:
            raise MonitorError("OCI CLI not found on PATH. Install it, or use OCI Cloud Shell or the supplied container.")

    def page(self, scope, token=None):
        args = [self.executable, "bv", "block-volume-replica", "list", "--region", scope["region"],
                "--compartment-id", scope["compartment_id"], "--limit", str(self.cfg["page_size"]),
                "--output", "json", "--cli-rc-file", os.devnull, "--no-retry",
                "--connection-timeout", "10", "--read-timeout", "30"]
        for flag, value in (("--availability-domain", scope.get("availability_domain")), ("--page", token),
                            ("--profile", self.cfg.get("profile")), ("--config-file", self.cfg.get("oci_config_file")),
                            ("--auth", None if self.cfg["auth"] == "auto" else self.cfg["auth"])):
            if value:
                args += [flag, value]
        env = dict(os.environ)
        for key in ("OCI_CLI_QUERY", "OCI_CLI_ENDPOINT", "OCI_CLI_CLI_RC_FILE", "OCI_CLI_AUTO_PROMPT"):
            env.pop(key, None)
        env["OCI_CLI_PAGER"] = ""
        for attempt in range(self.cfg["max_retries"] + 1):
            try:
                result = self.runner(args, capture_output=True, text=True, timeout=self.cfg["cli_timeout_seconds"], env=env)
                if result.returncode:
                    # OCI CLI releases can print ServiceError JSON to stdout.
                    raise cli_error(result.stderr + "\n" + result.stdout)
                try:
                    payload = json.loads(result.stdout)
                except ValueError as exc:
                    raise ScanError("INVALID_RESPONSE", "OCI CLI returned invalid JSON; check CLI configuration") from exc
                if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                    raise ScanError("INVALID_RESPONSE", "Replica list response did not contain a data array")
                token = payload.get("opc-next-page")
                if token is not None and (not isinstance(token, str) or not token):
                    raise ScanError("INVALID_RESPONSE", "Invalid pagination token")
                return payload["data"], token
            except subprocess.TimeoutExpired:
                error = ScanError("TIMEOUT", "OCI list request timed out", True)
            except ScanError as exc:
                error = exc
            except OSError as exc:
                raise ScanError("CLI_UNAVAILABLE", "Could not execute OCI CLI") from exc
            if not error.retryable or attempt == self.cfg["max_retries"]:
                raise error
            self.sleeper(min(2 ** attempt, 8) + random.random())


def normalize_replica(raw, scope, observed_at):
    if not isinstance(raw, dict):
        raise MonitorError("Replica entry must be an object")
    rid = raw.get("id")
    if not isinstance(rid, str) or not rid.startswith("ocid1.blockvolumereplica."):
        raise MonitorError("Invalid replica OCID")
    if raw.get("compartment-id") != scope["compartment_id"]:
        raise MonitorError("Replica belongs to a different compartment")
    if scope.get("availability_domain") and raw.get("availability-domain") != scope["availability_domain"]:
        raise MonitorError("Replica belongs to a different availability domain")
    created = parse_time(raw.get("time-created"))
    synced = parse_time(raw["time-last-synced"]) if raw.get("time-last-synced") else None
    if created > observed_at or (synced and synced > observed_at):
        raise MonitorError("Replica timestamp is in the future; check runner clock")
    lifecycle = raw.get("lifecycle-state")
    if not isinstance(lifecycle, str) or not lifecycle:
        raise MonitorError("Missing lifecycle state")
    total = raw.get("total-data-transferred-in-gbs")
    if total is not None:
        number(total, "total transferred GB", 0, 10 ** 18)
    size = raw.get("size-in-gbs")
    if size is not None:
        number(size, "size GB", 0, 10 ** 18)
    return {"replica_id": rid, "scope": scope_key(scope), "region": scope["region"],
            "compartment_id": scope["compartment_id"], "availability_domain": raw.get("availability-domain"),
            "display_name": str(raw.get("display-name") or ""), "source_volume_id": raw.get("block-volume-id"),
            "size_gb": size, "created_at": stamp(created), "lifecycle_state": lifecycle,
            "last_sync_at": stamp(synced) if synced else None, "total_transferred_gb": total}


def observe(prior, replica, observed_at):
    """Only a previously observed PROVISIONING -> AVAILABLE establishes duration."""
    now = stamp(observed_at)
    row = copy.deepcopy(prior) if prior else {
        "first_seen_at": now, "initial_sync_tracking": "unknown_first_state",
        "last_provisioning_observed_at": None, "first_available_observed_at": None,
        "initial_sync_elapsed_upper_seconds": None, "initial_sync_elapsed_lower_seconds": None,
        "transferred_gb_at_initial_completion": None,
        "transfer_interval_start_at": None, "transfer_interval_end_at": None,
        "transferred_gb_in_interval": None, "transfer_counter_reset": False,
    }
    if prior and (prior["created_at"] != replica["created_at"] or observed_at < parse_time(prior["last_seen_at"])):
        raise MonitorError("Replica identity timestamp changed or runner clock moved backwards")
    if not prior:
        if replica["lifecycle_state"] == "PROVISIONING":
            row["initial_sync_tracking"] = "tracking"
        elif replica["lifecycle_state"] in {"AVAILABLE", "ACTIVATING"}:
            row["initial_sync_tracking"] = "unknown_preexisting"
    tracking = row["initial_sync_tracking"]
    # Old checkpoints have no completion counter. Never backfill from a later scan.
    row.setdefault("transferred_gb_at_initial_completion", None)
    if tracking in {"tracking", "incomplete"}:
        if replica["lifecycle_state"] == "PROVISIONING":
            row["initial_sync_tracking"] = "tracking"
            row["last_provisioning_observed_at"] = now
        elif replica["lifecycle_state"] == "AVAILABLE":
            row["initial_sync_tracking"] = "observed"
            row["first_available_observed_at"] = now
            row["transferred_gb_at_initial_completion"] = replica["total_transferred_gb"]
            row["initial_sync_elapsed_upper_seconds"] = (observed_at - parse_time(replica["created_at"])).total_seconds()
            row["initial_sync_elapsed_lower_seconds"] = (parse_time(row["last_provisioning_observed_at"]) - parse_time(replica["created_at"])).total_seconds()
        else:
            row["initial_sync_tracking"] = "incomplete"
    row["transferred_gb_in_interval"] = None
    row["transfer_interval_start_at"] = None
    row["transfer_interval_end_at"] = None
    row["transfer_counter_reset"] = False
    if prior and prior.get("total_transferred_gb") is not None and replica["total_transferred_gb"] is not None:
        delta = replica["total_transferred_gb"] - prior["total_transferred_gb"]
        row["transfer_counter_reset"] = delta < 0
        if delta >= 0:
            row["transferred_gb_in_interval"] = delta
            row["transfer_interval_start_at"] = prior["last_seen_at"]
            row["transfer_interval_end_at"] = now
    row.update(replica)
    row.update({"last_seen_at": now, "telemetry_status": "OBSERVED"})
    return row


def scan(state, cfg, client, clock=utcnow):
    result = copy.deepcopy(state)
    active = {scope_key(s) for s in cfg["scopes"]}
    for row in result["replicas"].values():
        if row["scope"] not in active:
            row["telemetry_status"] = "OUT_OF_SCOPE"
    for scope in cfg["scopes"]:
        key = scope_key(scope)
        status = {"region": scope["region"], "compartment_id": scope["compartment_id"],
                  "started_at": stamp(clock()), "ok": False, "pages": 0, "error_code": None}
        previous_status = result["scopes"].get(key, {})
        status["last_success_at"] = previous_status.get("last_success_at")
        try:
            raw_records, tokens, token = [], set(), None
            while True:
                page, token = client.page(scope, token)
                status["pages"] += 1
                received_at = clock()
                raw_records.extend((record, received_at) for record in page)
                if not token:
                    break
                if token in tokens:
                    raise ScanError("PAGINATION_LOOP", "OCI returned a repeated pagination token")
                tokens.add(token)
            observed_at = clock()
            if observed_at < parse_time(status["started_at"]):
                raise MonitorError("Runner clock moved backwards during a scan")
            normalized = [(normalize_replica(r, scope, received_at), received_at) for r, received_at in raw_records]
            ids = [r["replica_id"] for r, _ in normalized]
            if len(ids) != len(set(ids)):
                raise MonitorError("Duplicate replica returned across list pages")
            selected = set(scope.get("replica_ids", ids))
            normalized = [(r, at) for r, at in normalized if r["replica_id"] in selected]
            # Stage the whole scope: an invalid later page must not falsely mark rows missing.
            updates = {r["replica_id"]: observe(result["replicas"].get(r["replica_id"]), r, at) for r, at in normalized}
            for row in result["replicas"].values():
                if row["scope"] == key:
                    row["telemetry_status"] = "NOT_RETURNED"
            result["replicas"].update(updates)
            missing_selected = selected - set(updates)
            status.update({"ok": not missing_selected, "last_success_at": stamp(observed_at),
                           "observed_replicas": len(updates), "missing_selected_replicas": sorted(missing_selected),
                           "error_code": "SELECTED_REPLICA_NOT_RETURNED" if missing_selected else None})
        except (MonitorError, ScanError) as exc:
            status["error_code"] = getattr(exc, "code", "INVALID_REPLICA_DATA")
            status["message"] = str(exc)
            for row in result["replicas"].values():
                if row["scope"] == key:
                    row["telemetry_status"] = "SCAN_FAILED"
        status["finished_at"] = stamp(clock())
        result["scopes"][key] = status
    result["last_scan_finished_at"] = stamp(clock())
    result["last_scan_ok"] = all(result["scopes"][key]["ok"] for key in active)
    result["tool_version"] = VERSION
    return result


def make_report(state, cfg, generated_at):
    rows = []
    for record in sorted(state["replicas"].values(), key=lambda r: (r["region"], r["display_name"], r["replica_id"])):
        row = copy.deepcopy(record)
        row.setdefault("transferred_gb_at_initial_completion", None)
        row["observation_age_seconds"] = max(0, (generated_at - parse_time(row["last_seen_at"])).total_seconds())
        row["reported_sync_age_seconds"] = None
        row["initial_sync_elapsed_seconds_so_far"] = None
        if row["telemetry_status"] != "OBSERVED":
            health = row["telemetry_status"]
        elif row["lifecycle_state"] == "FAULTY":
            health = "FAULTY"
        elif row["lifecycle_state"] == "PROVISIONING":
            elapsed = (parse_time(row["last_seen_at"]) - parse_time(row["created_at"])).total_seconds()
            row["initial_sync_elapsed_seconds_so_far"] = elapsed
            health = "INITIAL_SYNC_OVERDUE" if elapsed > cfg["initial_sync_warning_seconds"] else "INITIALIZING"
        elif row["lifecycle_state"] == "AVAILABLE":
            if row["last_sync_at"] is None:
                health = "SYNC_TIMESTAMP_UNAVAILABLE"
            else:
                age = (parse_time(row["last_seen_at"]) - parse_time(row["last_sync_at"])).total_seconds()
                row["reported_sync_age_seconds"] = age
                health = "REPORTED_SYNC_AGE_HIGH" if age > cfg["stale_after_seconds"] else "AVAILABLE_WITH_RECENT_SYNC"
        else:
            health = "LIFECYCLE_" + row["lifecycle_state"]
        row["status"] = health
        rows.append(row)
    active_scopes = [state["scopes"][scope_key(s)] for s in cfg["scopes"] if scope_key(s) in state["scopes"]]
    return {"tool_version": VERSION, "generated_at": stamp(generated_at), "last_scan_finished_at": state["last_scan_finished_at"],
            "scan_ok": state["last_scan_ok"], "scopes": active_scopes, "replicas": rows,
            "measurement": "Observed replica creation-to-first-availability time; not exact copy duration or application RTO. Sync age is calculated at last_seen_at, not report generation. Bounds describe observed lifecycle visibility, not guaranteed backend transition times."}


CSV_FIELDS = ["replica_id", "display_name", "region", "compartment_id", "availability_domain", "source_volume_id", "status",
              "lifecycle_state", "telemetry_status", "created_at", "first_seen_at", "last_seen_at", "observation_age_seconds",
              "initial_sync_tracking", "last_provisioning_observed_at", "first_available_observed_at",
              "initial_sync_elapsed_lower_seconds", "initial_sync_elapsed_upper_seconds", "initial_sync_elapsed_seconds_so_far",
              "transferred_gb_at_initial_completion",
              "last_sync_at", "reported_sync_age_seconds", "total_transferred_gb", "transferred_gb_in_interval",
              "transfer_interval_start_at", "transfer_interval_end_at", "transfer_counter_reset", "size_gb"]


def csv_cell(value):
    # Defend spreadsheet users from formula execution through cloud display names.
    if isinstance(value, str) and (value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n"))):
        return "'" + value
    return value


INITIAL_SYNC_LABELS = {
    "observed": "Initial sync captured",
    "tracking": "Initial sync in progress",
    "unknown_preexisting": "Not captured — already available at first check",
    "unknown_first_state": "Not captured — provisioning not seen at first check",
    "incomplete": "Tracking interrupted — completion not captured",
}


def initial_duration_label(row):
    lower = row.get("initial_sync_elapsed_lower_seconds")
    upper = row.get("initial_sync_elapsed_upper_seconds")
    if row["initial_sync_tracking"] == "observed" and lower is not None and upper is not None:
        return f"{lower / 60:.2f}–{upper / 60:.2f} min"
    if row["initial_sync_tracking"] == "tracking":
        return "In progress"
    return "Not captured"


def save_outputs(state, cfg, generated_at):
    directory = Path(cfg["data_directory"])
    report = make_report(state, cfg, generated_at)
    atomic_write(directory / "checkpoint.json", json.dumps(state, indent=2, allow_nan=False) + "\n")
    atomic_write(directory / "report.json", json.dumps(report, indent=2, allow_nan=False) + "\n")
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows({k: csv_cell(v) for k, v in row.items()} for row in report["replicas"])
    atomic_write(directory / "report.csv", stream.getvalue())
    columns = [
        ("Replica", "display_name"), ("Destination region", "region"),
        ("Current status", "status"), ("Initial sync result", "initial_sync_result"),
        ("Initial sync elapsed range (minutes)", "initial_sync_duration"),
        ("Transferred at first completion check (GB)", "initial_completion_transfer"),
        ("Source volume capacity (GB)", "size_gb"), ("Replica creation time (UTC)", "created_at"),
        ("Last provisioning check (UTC)", "last_provisioning_observed_at"),
        ("Initial sync first seen complete (UTC)", "first_available_observed_at"),
        ("Latest sync reported by OCI (UTC)", "last_sync_at"),
        ("Current cumulative transferred (GB)", "total_transferred_gb"),
        ("Last successful collection (UTC)", "last_seen_at"),
    ]
    esc = lambda v: html.escape("Unknown" if v is None else str(v))
    display_rows = []
    for row in report["replicas"]:
        display = dict(row)
        display["status"] = row["status"].replace("_", " ").capitalize()
        display["initial_sync_result"] = INITIAL_SYNC_LABELS.get(row["initial_sync_tracking"], "Not captured")
        display["initial_sync_duration"] = initial_duration_label(row)
        total = row["transferred_gb_at_initial_completion"]
        if total is not None:
            display["initial_completion_transfer"] = total
        elif row["initial_sync_tracking"] == "observed":
            display["initial_completion_transfer"] = "Not captured / unavailable at completion"
        elif row["initial_sync_tracking"] == "tracking":
            display["initial_completion_transfer"] = "Pending completion"
        else:
            display["initial_completion_transfer"] = "Not captured"
        display_rows.append(display)
    def render_table(selected_columns):
        headers = "".join(f"<th scope='col'>{esc(label)}</th>" for label, _ in selected_columns)
        body = "".join("<tr>" + "".join(f"<td>{esc(row.get(k))}</td>" for _, k in selected_columns) + "</tr>"
                       for row in display_rows)
        return f"<div style='overflow:auto'><table><thead><tr>{headers}</tr></thead><tbody>{body}</tbody></table></div>"
    failures = "".join(f"<li>{esc(s['region'])}: {esc(s.get('error_code') or 'OK')}</li>" for s in report["scopes"])
    page = ("<!doctype html><html lang='en'><meta charset='utf-8'><title>OCI replication report</title>"
            "<style>body{font:15px system-ui;margin:32px;color:#202522}table{border-collapse:collapse;width:100%}"
            "th,td{padding:10px;border:1px solid #ccc;text-align:left;vertical-align:top}th{background:#edf3ef}"
            "section{padding:16px;background:#f3f5f3;margin:16px 0}small{display:block}</style>"
            f"<h1>Block Volume replication</h1><p>Scan: {'OK' if report['scan_ok'] else 'INCOMPLETE — check scope errors'}. "
            f"Generated {esc(report['generated_at'])}. All times UTC.</p><ul>{failures}</ul>"
            f"<section>{esc(report['measurement'])}<small>This is a static report; rerun the monitor to refresh. "
            "AVAILABLE_WITH_RECENT_SYNC is storage telemetry, not proof of application recoverability. "
            "A missing replica is not assumed deleted. Blank CSV values / Unknown here mean unavailable.</small></section>"
            "<section><strong>How to read initial sync:</strong> Initial sync captured means this checkpoint saw "
            "PROVISIONING followed by AVAILABLE. The elapsed range runs from replica creation to the last provisioning "
            "check and first completion check; it is not an exact backend copy time. The saved completion counter is "
            "OCI's cumulative transferred GB at that first completion check, not an exact initial-sync size. It may "
            "include subsequent writes copied before the check. Source volume capacity is allocated size, not transferred data. "
            "Reported zero is distinct from unavailable. Older checkpoints cannot reconstruct this counter from a later total. "
            "A captured initial sync remains a historical result even if the current status later changes.</section>"
            "<h2>Initial sync summary and current status</h2>" + render_table(columns[:7]) +
            "<h2>Collection timestamps and current transfer counter</h2>"
            "<p>These details separate the saved completion check from the latest collection. All times UTC.</p>" +
            render_table([columns[0]] + columns[7:]) + "</html>\n")
    atomic_write(directory / "report.html", page)
    return report


def run_scan(cfg, client, clock=utcnow):
    directory = Path(cfg["data_directory"])
    directory.mkdir(parents=True, exist_ok=True)
    with exclusive_lock(directory):
        state = read_state(directory / "checkpoint.json")
        state = scan(state, cfg, client, clock)
        return save_outputs(state, cfg, clock())


def demo(output):
    """Synthetic, labelled restart/recovery demonstration; never invokes OCI."""
    directory = Path(output).resolve()
    if (directory / "checkpoint.json").exists():
        raise MonitorError("Demo output already contains a checkpoint; choose a new --demo-output directory")
    scope = {"region": "us-ashburn-1", "compartment_id": "ocid1.compartment.oc1..demo"}
    cfg = {"data_directory": str(directory), "scopes": [scope], "stale_after_seconds": 1800, "initial_sync_warning_seconds": 7200}
    baseline = datetime(2026, 1, 1, tzinfo=UTC)
    def item(suffix, state, total=None, synced=None):
        return {"id": "ocid1.blockvolumereplica.oc1.iad.demo_" + suffix, "display-name": "SYNTHETIC DEMO " + suffix,
                "compartment-id": scope["compartment_id"], "availability-domain": "demo:AD-1",
                "block-volume-id": "ocid1.volume.oc1.phx.demo_" + suffix, "size-in-gbs": 50,
                "lifecycle-state": state, "time-created": stamp(baseline), "time-last-synced": synced,
                "total-data-transferred-in-gbs": total}
    class DemoClient:
        rows = []
        def page(self, scope, token=None):
            return self.rows, None
    client = DemoClient()
    for minute in (1, 3, 4):
        observed = baseline + timedelta(minutes=minute)
        client.rows = [item("new", "PROVISIONING" if minute < 3 else "AVAILABLE", None if minute < 3 else minute,
                            None if minute < 3 else stamp(observed - timedelta(seconds=30))),
                       item("preexisting", "AVAILABLE", 10, stamp(observed - timedelta(seconds=120)))]
        report = run_scan(cfg, client, lambda: observed)
        print(f"SYNTHETIC DEMO scan at +{minute}m: {len(report['replicas'])} replicas; checkpoint reloaded each time")
    print(f"Demo reports: {directory / 'report.html'}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--config", type=Path, help="JSON configuration; relative data paths resolve beside this file")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--once", action="store_true", help="One scan (default); suitable for cron")
    modes.add_argument("--watch", action="store_true", help="Repeat scans; Ctrl+C stops after preserving last committed checkpoint")
    modes.add_argument("--check-config", action="store_true", help="Validate configuration only; no OCI calls or files written")
    modes.add_argument("--demo", action="store_true", help="Run synthetic offline demonstration; no OCI credentials needed")
    parser.add_argument("--demo-output", default="demo-output", help="New output directory for --demo")
    parser.add_argument("--max-scans", type=int, help="Stop --watch after this many scans")
    args = parser.parse_args(argv)
    if args.max_scans is not None and (not args.watch or args.max_scans < 1):
        parser.error("--max-scans requires --watch and a positive count")
    try:
        if args.demo:
            if args.config:
                parser.error("--demo does not accept --config; it must not touch a live checkpoint")
            demo(args.demo_output)
            return 0
        if not args.config:
            parser.error("--config is required, except with --demo")
        cfg = load_config(args.config)
        if args.check_config:
            print(f"Configuration valid: {len(cfg['scopes'])} scope(s). No OCI calls made.")
            return 0
        client = CliClient(cfg)
        scans = 0
        while True:
            started = time.monotonic()
            report = run_scan(cfg, client)
            scans += 1
            print(json.dumps({"at": report["generated_at"], "scan_ok": report["scan_ok"],
                              "replicas_in_checkpoint": len(report["replicas"]),
                              "scope_errors": [{"region": s["region"], "code": s["error_code"]} for s in report["scopes"] if not s["ok"]],
                              "report": str(Path(cfg["data_directory"]) / "report.html")}), flush=True)
            if not args.watch or (args.max_scans and scans >= args.max_scans):
                return 0 if report["scan_ok"] else 2
            # Never overlap scans. A slow scan increases the actual observation interval.
            time.sleep(max(1, cfg["poll_seconds"] - (time.monotonic() - started)))
    except KeyboardInterrupt:
        print("Stopped. The last committed checkpoint is preserved.", file=sys.stderr)
        return 130
    except (MonitorError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
