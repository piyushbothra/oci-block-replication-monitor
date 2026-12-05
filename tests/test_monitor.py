import copy
import csv
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import replication_monitor as m

T = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
SCOPE = {"region": "us-ashburn-1", "compartment_id": "ocid1.compartment.oc1..testing"}


def config(directory):
    return {"scopes": [dict(SCOPE)], "data_directory": str(directory), "poll_seconds": 60,
            "stale_after_seconds": 1800, "initial_sync_warning_seconds": 7200,
            "page_size": 100, "auth": "auto", "profile": None, "oci_config_file": None,
            "max_retries": 2, "cli_timeout_seconds": 60}


def raw(i="new", lifecycle="PROVISIONING", total=None, synced=None, name=None):
    return {"id": "ocid1.blockvolumereplica.oc1.iad." + str(i), "display-name": name or str(i),
            "compartment-id": SCOPE["compartment_id"], "availability-domain": "test:AD-1",
            "block-volume-id": "ocid1.volume.oc1.phx." + str(i), "size-in-gbs": 50,
            "lifecycle-state": lifecycle, "time-created": m.stamp(T - timedelta(minutes=10)),
            "time-last-synced": m.stamp(synced) if synced else None,
            "total-data-transferred-in-gbs": total}


class FakeClient:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def page(self, scope, token=None):
        self.calls.append((scope, token))
        value = self.pages[token]
        if isinstance(value, Exception):
            raise value
        return copy.deepcopy(value)


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cfg = config(self.temp.name)

    def run_rows(self, rows, at=T):
        return m.run_scan(self.cfg, FakeClient({None: (rows, None)}), lambda: at)

    def test_restart_preserves_first_availability_and_bounds(self):
        self.run_rows([raw()], T)
        self.run_rows([raw()], T + timedelta(minutes=2))
        report = self.run_rows([raw(lifecycle="AVAILABLE", synced=T)], T + timedelta(minutes=3))
        row = report["replicas"][0]
        self.assertEqual(row["initial_sync_tracking"], "observed")
        self.assertEqual(row["initial_sync_elapsed_lower_seconds"], 720)
        self.assertEqual(row["initial_sync_elapsed_upper_seconds"], 780)
        first = row["first_available_observed_at"]
        report = self.run_rows([raw(lifecycle="AVAILABLE", synced=T)], T + timedelta(minutes=5))
        self.assertEqual(report["replicas"][0]["first_available_observed_at"], first)
        self.assertEqual(report["replicas"][0]["initial_sync_elapsed_upper_seconds"], 780)

    def test_preexisting_available_does_not_invent_duration(self):
        row = self.run_rows([raw(lifecycle="AVAILABLE", synced=T)])["replicas"][0]
        self.assertEqual(row["initial_sync_tracking"], "unknown_preexisting")
        self.assertIsNone(row["first_available_observed_at"])
        self.assertIsNone(row["initial_sync_elapsed_upper_seconds"])

    def test_completion_counter_is_frozen_across_restart_and_failed_scan(self):
        self.run_rows([raw(total=1)])
        at = T + timedelta(minutes=1)
        row = self.run_rows([raw(lifecycle="AVAILABLE", total=4, synced=T)], at)["replicas"][0]
        self.assertEqual(row["transferred_gb_at_initial_completion"], 4)
        row = self.run_rows([raw(lifecycle="AVAILABLE", total=9, synced=T)], at + timedelta(minutes=1))["replicas"][0]
        self.assertEqual(row["total_transferred_gb"], 9)
        self.assertEqual(row["transferred_gb_at_initial_completion"], 4)
        report = m.run_scan(self.cfg, FakeClient({None: m.ScanError("TIMEOUT", "timeout")}), lambda: at + timedelta(minutes=2))
        self.assertEqual(report["replicas"][0]["transferred_gb_at_initial_completion"], 4)
        csv_row = next(csv.DictReader(io.StringIO((Path(self.temp.name) / "report.csv").read_text())))
        self.assertEqual(csv_row["transferred_gb_at_initial_completion"], "4")

    def test_null_completion_counter_is_not_filled_from_a_later_total(self):
        self.run_rows([raw(total=1)])
        row = self.run_rows([raw(lifecycle="AVAILABLE", total=None)], T + timedelta(minutes=1))["replicas"][0]
        self.assertIsNone(row["transferred_gb_at_initial_completion"])
        row = self.run_rows([raw(lifecycle="AVAILABLE", total=8)], T + timedelta(minutes=2))["replicas"][0]
        self.assertIsNone(row["transferred_gb_at_initial_completion"])

    def test_zero_at_completion_is_retained_and_preexisting_counter_not_captured(self):
        self.run_rows([raw()])
        rows = self.run_rows([raw(lifecycle="AVAILABLE", total=0), raw("old", "AVAILABLE", total=12)],
                             T + timedelta(minutes=1))["replicas"]
        by_name = {r["display_name"]: r for r in rows}
        self.assertEqual(by_name["new"]["transferred_gb_at_initial_completion"], 0)
        self.assertIsNone(by_name["old"]["transferred_gb_at_initial_completion"])

    def test_legacy_checkpoint_keeps_unknown_completion_counter_after_upgrade(self):
        self.run_rows([raw()])
        self.run_rows([raw(lifecycle="AVAILABLE", total=4)], T + timedelta(minutes=1))
        path = Path(self.temp.name) / "checkpoint.json"
        state = json.loads(path.read_text())
        for row in state["replicas"].values():
            row.pop("transferred_gb_at_initial_completion")
        state["tool_version"] = "1.0.0"
        path.write_text(json.dumps(state))
        # Rendering an old checkpoint and resuming collection both leave it unknown.
        report = m.make_report(m.read_state(path), self.cfg, T + timedelta(minutes=2))
        self.assertIsNone(report["replicas"][0]["transferred_gb_at_initial_completion"])
        row = self.run_rows([raw(lifecycle="AVAILABLE", total=10)], T + timedelta(minutes=3))["replicas"][0]
        self.assertEqual(row["initial_sync_elapsed_upper_seconds"], 660)
        self.assertIsNone(row["transferred_gb_at_initial_completion"])

    def test_html_explains_completion_and_renders_duration_range_in_minutes(self):
        self.run_rows([raw()])
        self.run_rows([raw(lifecycle="AVAILABLE", total=4)], T + timedelta(minutes=1))
        page = (Path(self.temp.name) / "report.html").read_text()
        self.assertIn("Initial sync captured", page)
        self.assertIn("10.00–11.00 min", page)
        self.assertIn("Transferred at first completion check (GB)", page)
        self.assertIn("not an exact initial-sync size", page)
        self.assertIn("Initial sync first seen complete (UTC)", page)
        self.assertIn("Replica creation time (UTC)", page)
        self.assertNotIn("First completion check (UTC)", page)
        self.assertNotIn("Replica created (UTC)", page)
        self.assertNotIn("initial sync tracking", page)
        self.assertNotIn("initial sync elapsed upper seconds", page)

    def test_already_activating_does_not_invent_duration(self):
        row = self.run_rows([raw(lifecycle="ACTIVATING")])["replicas"][0]
        self.assertEqual(row["initial_sync_tracking"], "unknown_preexisting")

    def test_pagination_scales_in_pages_for_250_replicas(self):
        client = FakeClient({None: ([raw(i) for i in range(100)], "p2"),
                             "p2": ([raw(i) for i in range(100, 200)], "p3"),
                             "p3": ([raw(i) for i in range(200, 250)], None)})
        report = m.run_scan(self.cfg, client, lambda: T)
        self.assertEqual(len(report["replicas"]), 250)
        self.assertEqual(len(client.calls), 3)
        self.assertEqual(report["scopes"][0]["pages"], 3)

    def test_partial_page_failure_never_marks_replica_deleted_or_updates_half_scope(self):
        self.run_rows([raw(total=2)])
        client = FakeClient({None: ([raw(total=3)], "p2"), "p2": m.ScanError("NotAuthenticated", "HTTP 401")})
        report = m.run_scan(self.cfg, client, lambda: T + timedelta(minutes=1))
        row = report["replicas"][0]
        self.assertFalse(report["scan_ok"])
        self.assertEqual(row["telemetry_status"], "SCAN_FAILED")
        self.assertEqual(row["total_transferred_gb"], 2)
        self.assertEqual(row["last_seen_at"], m.stamp(T))
        self.assertIsNone(row["reported_sync_age_seconds"])

    def test_polling_outage_widens_observation_bounds(self):
        self.run_rows([raw()])
        m.run_scan(self.cfg, FakeClient({None: m.ScanError("TIMEOUT", "timeout")}), lambda: T + timedelta(minutes=1))
        row = self.run_rows([raw(lifecycle="AVAILABLE", synced=T)], T + timedelta(minutes=15))["replicas"][0]
        self.assertEqual(row["initial_sync_elapsed_lower_seconds"], 600)
        self.assertEqual(row["initial_sync_elapsed_upper_seconds"], 1500)

    def test_metric_like_sync_timestamp_cannot_override_provisioning(self):
        row = self.run_rows([raw(synced=T - timedelta(seconds=10))])["replicas"][0]
        self.assertEqual(row["status"], "INITIALIZING")
        self.assertIsNone(row["reported_sync_age_seconds"])

    def test_available_without_sync_timestamp_is_unknown(self):
        row = self.run_rows([raw(lifecycle="AVAILABLE")])["replicas"][0]
        self.assertEqual(row["status"], "SYNC_TIMESTAMP_UNAVAILABLE")

    def test_null_zero_and_reset_transfer_values_are_distinct(self):
        row = self.run_rows([raw()])["replicas"][0]
        self.assertIsNone(row["total_transferred_gb"])
        row = self.run_rows([raw(total=0)], T + timedelta(minutes=1))["replicas"][0]
        self.assertEqual(row["total_transferred_gb"], 0)
        self.assertIsNone(row["transferred_gb_in_interval"])
        row = self.run_rows([raw(total=5)], T + timedelta(minutes=2))["replicas"][0]
        self.assertEqual(row["transferred_gb_in_interval"], 5)
        self.assertEqual(row["transfer_interval_start_at"], m.stamp(T + timedelta(minutes=1)))
        row = self.run_rows([raw(total=1)], T + timedelta(minutes=3))["replicas"][0]
        self.assertTrue(row["transfer_counter_reset"])
        self.assertIsNone(row["transferred_gb_in_interval"])

    def test_missing_replica_is_not_assumed_deleted_and_can_return(self):
        self.run_rows([raw()])
        row = self.run_rows([], T + timedelta(minutes=1))["replicas"][0]
        self.assertEqual(row["status"], "NOT_RETURNED")
        self.assertEqual(row["last_seen_at"], m.stamp(T))
        row = self.run_rows([raw(lifecycle="AVAILABLE", synced=T)], T + timedelta(minutes=2))["replicas"][0]
        self.assertEqual(row["initial_sync_tracking"], "observed")

    def test_new_replica_id_gets_new_timer(self):
        self.run_rows([raw()])
        report = self.run_rows([raw("replacement")], T + timedelta(minutes=1))
        by_name = {r["display_name"]: r for r in report["replicas"]}
        self.assertEqual(by_name["new"]["status"], "NOT_RETURNED")
        self.assertEqual(by_name["replacement"]["initial_sync_tracking"], "tracking")

    def test_unknown_future_lifecycle_never_reports_ready(self):
        row = self.run_rows([raw(lifecycle="FUTURE_STATE", synced=T)])["replicas"][0]
        self.assertEqual(row["status"], "LIFECYCLE_FUTURE_STATE")

    def test_empty_successful_scan_is_distinct_from_failure(self):
        report = self.run_rows([])
        self.assertTrue(report["scan_ok"])
        self.assertEqual(report["replicas"], [])

    def test_explicit_selected_id_missing_is_scan_failure(self):
        self.cfg["scopes"][0]["replica_ids"] = [raw()["id"]]
        report = self.run_rows([])
        self.assertFalse(report["scan_ok"])
        self.assertEqual(report["scopes"][0]["error_code"], "SELECTED_REPLICA_NOT_RETURNED")

    def test_repeated_page_token_and_duplicate_rows_fail_scope(self):
        for client in (FakeClient({None: ([raw()], "x"), "x": ([], "x")}),
                       FakeClient({None: ([raw(), raw()], None)})):
            report = m.run_scan(self.cfg, client, lambda: T)
            self.assertFalse(report["scan_ok"])
            self.assertEqual(report["replicas"], [])

    def test_invalid_or_future_timestamps_reject_scope(self):
        for value in ("2026-01-01T12:00:00", "bad", m.stamp(T + timedelta(days=1))):
            item = raw()
            item["time-created"] = value
            self.assertFalse(self.run_rows([item])["scan_ok"])

    def test_clock_rollback_does_not_overwrite_valid_observation(self):
        self.run_rows([raw()])
        report = self.run_rows([raw()], T - timedelta(minutes=1))
        self.assertFalse(report["scan_ok"])
        self.assertEqual(report["replicas"][0]["last_seen_at"], m.stamp(T))

    def test_corrupt_checkpoint_fails_closed_and_stays_unchanged(self):
        p = Path(self.temp.name) / "checkpoint.json"
        p.write_text('{"corrupt":true}')
        with self.assertRaises(m.MonitorError):
            self.run_rows([raw()])
        self.assertEqual(p.read_text(), '{"corrupt":true}')

    def test_reports_escape_html_and_spreadsheet_formulas(self):
        self.run_rows([raw(name='=HYPERLINK("x")<script>alert(1)</script>')])
        page = (Path(self.temp.name) / "report.html").read_text()
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)
        with (Path(self.temp.name) / "report.csv").open(newline="") as f:
            self.assertTrue(next(csv.DictReader(f))["display_name"].startswith("'="))

    def test_local_lock_prevents_concurrent_writer_and_releases(self):
        with m.exclusive_lock(Path(self.temp.name)):
            with self.assertRaises(m.MonitorError):
                with m.exclusive_lock(Path(self.temp.name)):
                    pass
        with m.exclusive_lock(Path(self.temp.name)):
            pass

    def test_faulty_overdue_and_stale_statuses(self):
        rows = [raw("faulty", "FAULTY"), raw("stale", "AVAILABLE", synced=T - timedelta(hours=2)), raw("initial")]
        self.cfg["initial_sync_warning_seconds"] = 60
        report = self.run_rows(rows)
        states = {r["display_name"]: r["status"] for r in report["replicas"]}
        self.assertEqual(states, {"faulty": "FAULTY", "stale": "REPORTED_SYNC_AGE_HIGH", "initial": "INITIAL_SYNC_OVERDUE"})

    def test_removed_scope_does_not_look_current(self):
        self.run_rows([raw()])
        self.cfg["scopes"] = [{"region": "us-phoenix-1", "compartment_id": SCOPE["compartment_id"]}]
        report = m.run_scan(self.cfg, FakeClient({None: ([], None)}), lambda: T)
        self.assertEqual(report["replicas"][0]["status"], "OUT_OF_SCOPE")

    def test_bad_second_page_record_does_not_commit_partial_inventory(self):
        self.run_rows([raw(total=2)])
        bad = raw("invalid")
        bad["compartment-id"] = "ocid1.compartment.oc1..different"
        report = m.run_scan(self.cfg, FakeClient({None: ([raw(total=3)], "next"), "next": ([bad], None)}), lambda: T)
        self.assertFalse(report["scan_ok"])
        self.assertEqual(report["replicas"][0]["total_transferred_gb"], 2)


class CliTests(unittest.TestCase):
    def client(self, runner, retries=2):
        cfg = config("unused")
        cfg["max_retries"] = retries
        with patch.object(m.shutil, "which", return_value="/fake/oci"):
            return m.CliClient(cfg, runner=runner, sleeper=lambda _: None)

    def test_only_list_command_and_explicit_scopes_are_used(self):
        calls = []
        def runner(args, **kwargs):
            calls.append((args, kwargs))
            return subprocess.CompletedProcess(args, 0, json.dumps({"data": [raw()], "opc-next-page": "next"}), "")
        client = self.client(runner)
        rows, token = client.page(SCOPE)
        args = calls[0][0]
        self.assertEqual(args[1:4], ["bv", "block-volume-replica", "list"])
        self.assertIn("--no-retry", args)
        self.assertIn(SCOPE["compartment_id"], args)
        self.assertNotIn("shell", calls[0][1])
        self.assertNotIn("OCI_CLI_AUTO_PROMPT", calls[0][1]["env"])
        self.assertEqual(token, "next")

    def test_429_retries_then_succeeds(self):
        replies = [subprocess.CompletedProcess([], 1, "", json.dumps({"status": 429, "code": "TooManyRequests"})),
                   subprocess.CompletedProcess([], 0, '{"data":[]}', "")]
        calls = []
        def runner(*a, **kw):
            calls.append(1)
            return replies.pop(0)
        self.assertEqual(self.client(runner).page(SCOPE), ([], None))
        self.assertEqual(len(calls), 2)

    def test_401_fails_without_retry_or_raw_stderr_leak(self):
        calls = []
        def runner(*a, **kw):
            calls.append(1)
            return subprocess.CompletedProcess([], 1, "", 'SECRET-EXAMPLE ' + json.dumps({"status": 401, "code": "NotAuthenticated"}))
        with self.assertRaises(m.ScanError) as raised:
            self.client(runner).page(SCOPE)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("SECRET", str(raised.exception))

    def test_timeout_is_bounded(self):
        calls = []
        def runner(*a, **kw):
            calls.append(1)
            raise subprocess.TimeoutExpired(a[0], 60)
        with self.assertRaises(m.ScanError) as raised:
            self.client(runner).page(SCOPE)
        self.assertEqual(raised.exception.code, "TIMEOUT")
        self.assertEqual(len(calls), 3)

    def test_oci_service_error_on_stdout_is_classified(self):
        def runner(*a, **kw):
            return subprocess.CompletedProcess([], 1, 'ServiceError:\n' + json.dumps({"status": 404, "code": "NotAuthorizedOrNotFound"}), "")
        with self.assertRaises(m.ScanError) as raised:
            self.client(runner).page(SCOPE)
        self.assertEqual(raised.exception.code, "NotAuthorizedOrNotFound")
        self.assertIn("HTTP 404", str(raised.exception))

    def test_invalid_success_response_does_not_become_empty_inventory(self):
        for payload in ('{"data":{}}', "not json", '{"data":[],"opc-next-page":42}'):
            def runner(*a, **kw):
                return subprocess.CompletedProcess([], 0, payload, "")
            with self.assertRaises(m.ScanError):
                self.client(runner).page(SCOPE)


class ConfigTests(unittest.TestCase):
    def load(self, raw):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(raw))
            return m.load_config(path)

    def test_example_requires_real_scope_and_validates_after_substitution(self):
        example = json.loads((ROOT / "config.example.json").read_text())
        with self.assertRaises(m.MonitorError):
            self.load(example)
        example["scopes"] = [SCOPE]
        self.assertTrue(Path(self.load(example)["data_directory"]).is_absolute())

    def test_bad_config_and_overlapping_scopes_fail_clearly(self):
        for change in ({"auth": []}, {"poll_seconds": 0}, {"max_retries": 0.5}, {"page_size": True},
                       {"scopes": [SCOPE, SCOPE]}, {"extra": True}):
            cfg = {"scopes": [SCOPE], **change}
            with self.assertRaises(m.MonitorError):
                self.load(cfg)


class EndToEndTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Executable fixture uses a POSIX shebang")
    def test_cli_process_restart_and_live_style_auth_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "oci"
            executable.write_text("#!/usr/bin/env python3\nimport json,os,sys\nfrom pathlib import Path\n"
                                  "args=sys.argv[1:]\n"
                                  "assert args[:3]==['bv','block-volume-replica','list']\n"
                                  "payload=json.loads(Path(os.environ['TEST_OCI_RESPONSE']).read_text())\n"
                                  "if payload.get('failure'):\n"
                                  " print(json.dumps({'status':401,'code':'NotAuthenticated'}),file=sys.stderr);sys.exit(1)\n"
                                  "print(json.dumps(payload))\n")
            executable.chmod(0o755)
            response_file = root / "response.json"
            item = raw()
            item["time-created"] = m.stamp(m.utcnow() - timedelta(minutes=10))
            response_file.write_text(json.dumps({"data": [item]}))
            cfg = root / "config.json"
            cfg.write_text(json.dumps({"scopes": [SCOPE], "data_directory": "data", "max_retries": 0}))
            env = {**os.environ, "PATH": str(root) + os.pathsep + os.environ["PATH"], "TEST_OCI_RESPONSE": str(response_file)}
            command = [sys.executable, str(ROOT / "replication_monitor.py"), "--config", str(cfg), "--once"]
            first = subprocess.run(command, capture_output=True, text=True, env=env, timeout=10)
            self.assertEqual(first.returncode, 0, first.stderr)
            item.update({"lifecycle-state": "AVAILABLE", "time-last-synced": m.stamp(m.utcnow() - timedelta(seconds=15)),
                         "total-data-transferred-in-gbs": 4})
            response_file.write_text(json.dumps({"data": [item]}))
            second = subprocess.run(command, capture_output=True, text=True, env=env, timeout=10)
            self.assertEqual(second.returncode, 0, second.stderr)
            report = json.loads((root / "data/report.json").read_text())
            self.assertEqual(report["replicas"][0]["initial_sync_tracking"], "observed")
            saved_completion = report["replicas"][0]["first_available_observed_at"]
            response_file.write_text('{"failure":true}')
            failed = subprocess.run(command, capture_output=True, text=True, env=env, timeout=10)
            self.assertEqual(failed.returncode, 2)
            report = json.loads((root / "data/report.json").read_text())
            self.assertFalse(report["scan_ok"])
            self.assertEqual(report["replicas"][0]["status"], "SCAN_FAILED")
            self.assertEqual(report["replicas"][0]["first_available_observed_at"], saved_completion)
            self.assertIsNone(report["replicas"][0]["reported_sync_age_seconds"])

    def test_offline_demo_runs_without_oci_and_reload_preserves_duration(self):
        with tempfile.TemporaryDirectory() as directory:
            proc = subprocess.run([sys.executable, str(ROOT / "replication_monitor.py"), "--demo", "--demo-output", directory],
                                  capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads((Path(directory) / "report.json").read_text())
            new = next(r for r in data["replicas"] if r["display_name"].endswith(" new"))
            self.assertEqual(new["initial_sync_elapsed_upper_seconds"], 180)
            self.assertEqual(new["transferred_gb_in_interval"], 1)
            second = subprocess.run([sys.executable, str(ROOT / "replication_monitor.py"), "--demo", "--demo-output", directory],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(second.returncode, 1)


if __name__ == "__main__":
    unittest.main()
