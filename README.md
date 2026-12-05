# OCI Block Volume replication monitor

One read-only Python tool discovers block volume replicas in configured **destination** regions and compartments, records initial synchronization observations, and writes HTML, CSV and JSON reports. It uses paginated list requests, not a process or GET request for every volume. No database or web server is required.

**Start with [START-HERE.md](START-HERE.md)** for customer setup, destination configuration, monitoring, local report storage, and restarting. Have your OCI administrator review [ADMIN-PREREQUISITES.md](ADMIN-PREREQUISITES.md) for access and network prerequisites. This README provides the detailed configuration and operations reference.

This package is a proof-of-concept utility for customer evaluation, not an Oracle-supported product. It does not change volumes, replication, IAM policies, or failover state. Version 1 monitors individual **block volume replicas** only; boot replicas and coordinated volume-group readiness are not included. Continuous operation requires a customer-managed persistent runner, retained checkpoint, authentication, and supervision. The package does not install a service or automatically send alerts or diagnostics.

## Customer setup, step by step

1. **Have your administrator confirm access.** Follow [Administrator prerequisites](ADMIN-PREREQUISITES.md) for IAM policies, authentication, and regional network access. Existing replication is required for live monitoring; this tool creates no volumes or replicas.
2. **Download the package.** Open [the latest release](https://github.com/piyushbothra/oci-block-replication-monitor/releases/latest) and download `oci-block-replication-monitor-1.0.2.zip` and its `.sha256` file. Use the named ZIP asset, which matches the instructions, rather than GitHub's automatically generated source archives.
3. **Open OCI Cloud Shell and extract the ZIP.** Follow [Start here, step 2](START-HERE.md#2-extract-the-package). Cloud Shell is suitable for a supervised evaluation.
4. **Enter your destination region and compartment.** The guided command in [step 3](START-HERE.md#3-set-the-destination-scope) creates the configuration without overwriting an existing file.
5. **Verify a live scan.** Follow [step 4](START-HERE.md#4-verify-collection), check `scan_ok`, and confirm that your expected replicas appear.
6. **Start monitoring.** Follow [step 5](START-HERE.md#5-start-monitoring). To observe initial synchronization, start before enabling the planned replication.
7. **Download your report and retain the checkpoint.** [Step 6](START-HERE.md#6-view-and-retain-your-results) explains the HTML/CSV/JSON reports, local storage, restart, and backups.
8. **For continuous operation, use a persistent host.** Follow [Scheduling](#how-to-schedule-on-an-existing-host) and assign an operational owner for authentication, backups, logs, and missed-scan alerts.

The complete copy-and-paste walkthrough is **[START-HERE.md](START-HERE.md)**. No GitHub account is needed to run a downloaded copy once you have access to the repository/release.

### Alternative: clone the repository

If you already use Git, you can run directly from a clone:

```sh
git clone https://github.com/piyushbothra/oci-block-replication-monitor.git
cd oci-block-replication-monitor
```

Continue at [Start here, step 3](START-HERE.md#3-set-the-destination-scope). For Cloud Shell report downloads, substitute `oci-block-replication-monitor/data/report.html` for the ZIP extraction path in that guide. Checkpoint and report locations still resolve relative to `config.json`.

## Try the offline demonstration

Python 3.10 or newer is sufficient for the demonstration. The live OCI CLI dependency is not needed.

```sh
python3 replication_monitor.py --demo
```

Open `demo-output/report.html`. Every resource is labelled **SYNTHETIC DEMO**. The example exercises three scans and reloads the checkpoint between scans. It shows one observed completion and one replica whose initial duration is unknown because it was already available at onboarding. These are simulated timestamps, not lab performance measurements.

Use a new `--demo-output /path/to/new-directory` for another demo. The demo refuses to overwrite a checkpoint.

## How to start live monitoring

Before starting, have an administrator review [ADMIN-PREREQUISITES.md](ADMIN-PREREQUISITES.md) and select the applicable statements from [iam-policy.template.txt](iam-policy.template.txt). They cover destination-compartment access, Cloud Shell access, regional network reachability, and the instance-principal alternative. The collector does not apply policies. The supplied replica policy is a starting grant, broader than the single list operation; a restricted-identity validation remains necessary.

1. Use an existing authenticated OCI CLI installation, or install the pinned CLI in a Python 3.12 virtual environment:

   ```sh
   python3.12 -m venv .venv
   . .venv/bin/activate
   python -m pip install -r requirements.txt
   oci --version
   ```

   OCI Cloud Shell already includes Python and OCI CLI, so installation is usually unnecessary there. Python 3.10+ is supported by the script; the supplied container targets Python 3.12. The core tool has no third-party imports.

2. Copy and edit the configuration:

   ```sh
   cp config.example.json config.json
   ```

   Replace `<DESTINATION_COMPARTMENT_OCID>` with the actual destination compartment OCID, and set its region. Add one scope for each destination region/compartment. Nested compartments are **not** discovered recursively. An optional `availability_domain` can restrict a scope; omit it to include all availability domains in that compartment/region. Overlapping scopes are rejected.

   Use `auth: "auto"` to inherit the CLI's existing authentication (including Cloud Shell). For a Compute runner with an existing instance-principal policy, use `auth: "instance_principal"`. For an existing named user profile, set `profile` to its name. For an existing CLI session-token profile, also set `auth: "security_token"`. This tool does not create or refresh login sessions. Session expiration becomes a reported scan failure.

   Have the tenancy administrator review [iam-policy.template.txt](iam-policy.template.txt). The monitor reads explicitly configured compartments; it does not enumerate the tenancy or apply any policy.

3. Validate configuration and take one scan:

   ```sh
   python3 replication_monitor.py --config config.json --check-config
   python3 replication_monitor.py --config config.json --once
   ```

   Open `data/report.html`, or use `data/report.csv` and `data/report.json`. Paths in the configuration resolve relative to the configuration file, so cron can run from another working directory. Inspect the `scan_ok` flag and per-scope errors before trusting a report.

To monitor initial synchronization, start the tool **before the replica becomes AVAILABLE**:

```sh
python3 replication_monitor.py --config config.json --watch
```

The default interval is 60 seconds. Ctrl+C stops the tool; completed writes remain in the checkpoint. To run a bounded observation:

```sh
python3 replication_monitor.py --config config.json --watch --max-scans 10
```

## How to schedule on an existing host

Use either one long-running `--watch` process managed by your existing service supervisor, **or** one cron invocation per minute. Do not schedule both against the same data directory. A local OS lock rejects overlapping writers; a crashed process releases its lock automatically. Use a local persistent filesystem, not an NFS share or object-store mount, for checkpoints and locking.

Example crontab (replace the executable and file paths with absolute paths on the runner):

```cron
* * * * * PATH=/usr/local/bin:/usr/bin:/bin /opt/replication-monitor/.venv/bin/python /opt/replication-monitor/replication_monitor.py --config /opt/replication-monitor/config.json --once >> /var/log/replication-monitor.log 2>&1
```

The OCI CLI executable must be on that job's PATH. If it is installed in the virtual environment, add `/opt/replication-monitor/.venv/bin` to PATH. Configure log rotation using the host's normal operations tooling. The script's JSON log line records scan success and scope error codes. Exit 0 means the scan succeeded, **not** that every replica is healthy; alert on the report's status fields separately. Exit 2 means at least one scope or explicitly selected replica could not be collected. Exit 1 means a local/configuration/CLI startup/persistence error; 130 means Ctrl+C.

OCI Resource Scheduler currently documents a one-hour minimum interval. Do not use it directly for this one-minute schedule, or keep a long-running collector in interactive Cloud Shell for production.

## What the reports mean

Initial synchronization is considered observed only if this checkpoint has seen the replica in `PROVISIONING` and subsequently sees `AVAILABLE`.

| Field | Meaning |
|---|---|
| `created_at` | Replica creation timestamp from OCI; not the source volume creation date or an exact data-transfer start |
| `last_provisioning_observed_at` | Last successful observation of provisioning |
| `first_available_observed_at` | First availability observed after tracking provisioning; saved once |
| `initial_sync_elapsed_lower_seconds` | Last provisioning observation minus replica creation |
| `initial_sync_elapsed_upper_seconds` | First observed availability minus replica creation; a conservative **observed elapsed time**, not exact copy duration |
| `initial_sync_tracking` | `tracking`, `observed`, `unknown_preexisting`, `unknown_first_state`, or `incomplete` |
| `transferred_gb_at_initial_completion` | Saved OCI cumulative transferred GB at the first captured completion check; immutable, not exact initial-sync size |
| `last_sync_at` | Latest sync timestamp reported by the replica API |
| `reported_sync_age_seconds` | Last successful observation time minus API last-sync time; populated only for AVAILABLE replicas with a valid timestamp |
| `total_transferred_gb` | API cumulative transferred GB, preserving null as unknown |
| `transferred_gb_in_interval` | Difference between two consecutive known cumulative totals; not an individual internal sync size |
| `transfer_interval_start_at`, `transfer_interval_end_at` | Actual observation interval for the transfer delta, including any collection gap |
| `transfer_counter_reset` | Counter went backwards; delta is left unknown |
| `last_seen_at` | Last successful observation of this resource |
| `observation_age_seconds` | Age of that observation when this static report was generated |

**Replica creation time (UTC)** is OCI’s creation time for this replica resource; it stays fixed across later syncs. **Initial sync first seen complete (UTC)** is the first monitor check showing AVAILABLE after this checkpoint saw provisioning; it stays fixed and is not the exact backend completion time.

The HTML report labels a saved `observed` result **Initial sync captured** and shows both duration bounds in minutes. Machine-readable tracking/status values remain unchanged for compatibility.

**Can this show initial-sync size?** OCI provides a cumulative transferred-data counter, not a dedicated initial-sync-size field. Version 1.0.1 saves `transferred_gb_at_initial_completion` at the same check that first sees AVAILABLE after provisioning. The HTML label is **Transferred at first completion check (GB)**. This may include changes replicated before that check and is not guaranteed exact initial-sync bytes. It is separate from current cumulative transfer and from source volume capacity. A missing counter at completion remains unknown even if OCI reports a value later; zero is retained as zero. A replica already available at onboarding has no captured completion counter.

Example: creation at 10:00, last observed provisioning at 10:09, first observed available at 10:10 gives an observed elapsed range of 9–10 minutes. Backend propagation and list consistency can add uncertainty; these are observation bounds, not guaranteed exact service-transition bounds. Long scans, failed requests, restarts, and outages widen the gap. The state machine does not pretend the configured poll interval was achieved.

If a replica is already AVAILABLE on the first scan, the tool reports `unknown_preexisting`; it does not manufacture an initial duration from the current last-sync time. Disabling and reenabling replication creates a different replica identity, which is tracked separately by OCID. Initial-sync results cannot be reconstructed for periods when no collector was observing provisioning.

The checkpoint retains completed initial-sync results and the latest observations. It does not append every poll to an ever-growing history. Keep backups of `checkpoint.json`; deleting it loses historical initial-sync observations. The immutable first-completion fields are present in each subsequent CSV/JSON export. Replicas no longer returned remain in the checkpoint with `NOT_RETURNED`; this does not assert deletion or continued protection.

The reports distinguish `INITIALIZING`, `INITIAL_SYNC_OVERDUE`, `FAULTY`, `AVAILABLE_WITH_RECENT_SYNC`, `REPORTED_SYNC_AGE_HIGH`, `SYNC_TIMESTAMP_UNAVAILABLE`, `SCAN_FAILED`, `NOT_RETURNED`, and `OUT_OF_SCOPE`. Unrecognized lifecycle states get `LIFECYCLE_<STATE>` and are never treated as ready. Health thresholds are customer choices, not Oracle guarantees.

**A graph with metric data does not establish initial-sync completion.** Validation observed sync-age metric points while the API still reported PROVISIONING and no last-sync timestamp. This tool uses lifecycle observations and the replica API, not metric onset. Storage availability and sync freshness are not proof of application consistency, application recoverability, or RTO. Measure RTO with recovery drills that include application validation.

All report times are UTC. Reports are static and must be regenerated; check their timestamps. Null JSON values appear blank in CSV and as Unknown in HTML. The API's GB counter is coarse and is neither allocated volume size nor unique logical application data. No transfer percentage or completion ETA is calculated.

## Upgrading from version 1.0.0

Stop the old collector and back up its configuration and data directory. Extract the new release to a separate installation directory, then copy `config.json` and the existing `data/` directory into it, preserving relative paths. If you use an absolute `data_directory`, keep that same path. Never start two writers against it. Run `--check-config`, then `--once`, inspect the report, and resume your existing watch/scheduler with the new executable path.

Existing completion times remain intact. Version 1.0.0 checkpoints did not save a completion counter, so version 1.0.1 shows **Not captured / unavailable at completion** for those historical results. It never substitutes today's cumulative total. Retain your backup before upgrading; do not delete the checkpoint to obtain a missing value.

## Configuration reference

| Key | Default | Purpose |
|---|---|---|
| `scopes` | Required | Explicit destination scopes: `region`, `compartment_id`, optional `availability_domain`, optional nonempty `replica_ids` allowlist |
| `data_directory` | `./data` | Persistent checkpoint, local lock and report directory |
| `poll_seconds` | 60 | Watch-mode target interval, at least 10 seconds; scans never overlap |
| `stale_after_seconds` | 1800 | Warning threshold for API-reported sync age on AVAILABLE replicas |
| `initial_sync_warning_seconds` | 7200 | Warning threshold while provisioning, measured from replica creation |
| `auth` | `auto` | `auto`, `api_key`, `instance_principal`, `security_token`, `resource_principal`, `instance_obo_user`, or `oke_workload_identity` |
| `profile` | null | Optional existing OCI CLI profile |
| `oci_config_file` | null | Optional existing CLI configuration file; authentication material is never copied to the checkpoint |
| `page_size` | 100 | Requested list-page size, 1–1000; actual pagination follows OCI's next-page token |
| `cli_timeout_seconds` | 60 | Timeout per CLI process, 1–600 seconds |
| `max_retries` | 2 | Additional attempts for timeout, HTTP 429 or HTTP 5xx; 0–5; exponential backoff with jitter |

The CLI is called only as `oci bv block-volume-replica list`. Each call explicitly specifies the destination scope, output format and page. Local CLI aliases/default-query files are disabled for reliable parsing. An `OCI_CLI_ENDPOINT` environment override is ignored, so this version uses the public region endpoints. Other standard CLI auth/proxy/certificate environment configuration is inherited. No OCI config/key/token is written to reports. Reports do contain resource names and OCIDs; apply your normal access and retention controls to the directory.

## Optional container

The Dockerfile installs the pinned official OCI CLI and runs as UID 10001. A container build is not required for the Python script. Supply the configuration read-only and the data directory as a persistent writable volume. For example, on Linux:

```sh
docker build -t oci-replication-monitor:1.0.2 .
docker run --rm \
  --mount type=bind,src=/opt/replication-monitor/config.json,dst=/run/monitor/config.json,readonly \
  --mount type=bind,src=/opt/replication-monitor/data,dst=/run/monitor/data \
  oci-replication-monitor:1.0.2 --config /run/monitor/config.json --once
```

Set `data_directory` to `/run/monitor/data`; pre-create the host directory writable by UID 10001. Prefer an existing instance principal on an OCI Compute runner (`auth: "instance_principal"`) rather than embedding keys in an image. Existing user credentials can instead be mounted read-only at their configured paths; referenced private-key paths must be valid inside the container. Do not copy credentials into the build context. The Dockerfile is supplied as an optional deployment recipe; consult VALIDATION.md for what was actually tested.

## Optional Object Storage report publishing

Version 1 uses a **local persistent checkpoint**. It does not implement a distributed lock or a remote-checkpoint backend. To keep reports in an existing bucket, an operator can explicitly upload an export after a successful run:

```sh
oci os object put --namespace-name YOUR_NAMESPACE --bucket-name YOUR_BUCKET \
  --name replication-reports/report.json --file /absolute/path/data/report.json --force
```

This optional publishing command writes to Object Storage and requires separately approved bucket access. It is not executed by the monitor. Add the applicable CLI auth/profile flags for your runner. Prefer dated object names for retained report history. Uploading only reports does not make the checkpoint portable: retain/back up the local checkpoint separately, and have only one writer for it.

## Troubleshooting

| Symptom | Action |
|---|---|
| `NotAuthenticated` / HTTP 401 | Check the chosen profile/auth mode and session expiration; refresh the session using your normal OCI sign-in process |
| `NotAuthorizedOrNotFound` / HTTP 404 | Confirm the destination region/compartment and ask the administrator to verify scoped read permissions |
| No replicas but scan OK | Confirm this is the **destination**, not source, region and the right compartment; add explicit `replica_ids` if an expected replica must be present |
| `SCAN_FAILED` | Read per-scope error codes; last good observations are retained and are not presented as fresh |
| `NOT_RETURNED` | Investigate deletion, compartment moves, scope filters and permissions; do not assume protection remains in place |
| No initial duration | Monitoring probably started after availability, or availability has not been observed yet; inspect `initial_sync_tracking` |
| `INITIAL_SYNC_OVERDUE` | Compare the warning threshold with workload size and Oracle guidance; this status is not proof that replication failed |
| Another monitor holds the lock | Remove duplicate cron/watch jobs; the lock is released by the OS when its owning process exits |
| Corrupt checkpoint | Stop the runner and restore its backup; the script refuses to silently reset historical observations |
| Empty/missing transferred GB | OCI has not reported a value; this is distinct from measured zero |
| Reports stop changing | Alert on the runner's exit status, missing scheduled executions, and report age; this tool is not its own independent watchdog |

## Verification and sources

Run `python3 -m unittest discover -s tests -v`. See [VALIDATION.md](VALIDATION.md) for recorded results and remaining live acceptance checks.

- [ListBlockVolumeReplicas CLI and pagination](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/bv/block-volume-replica/list.html)
- [Replica fields](https://docs.oracle.com/en-us/iaas/tools/python/latest/api/core/models/oci.core.models.BlockVolumeReplica.html)
- [Initial-sync completion indicator](https://docs.oracle.com/en-us/iaas/Content/Block/Concepts/volumegroupreplication.htm)
- [Native replication metrics](https://docs.oracle.com/en-us/iaas/Content/Block/References/volumemetrics-reference.htm)
- [OCI CLI authentication options](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/oci.html)
- [Resource Scheduler minimum interval](https://docs.oracle.com/en-us/iaas/Content/resource-scheduler/tasks/create-manage.htm)
- [Core service policy reference](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/corepolicyreference.htm)
