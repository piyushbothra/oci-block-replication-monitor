# Start here: OCI Block Volume replication monitor

Use this package to monitor block volume replicas in your OCI tenancy. It reports replica status, API-reported last-sync age, cumulative data transferred, and initial-sync elapsed bounds when it observes a replica from provisioning through availability.

The monitor collects replicas in batches. It saves a local checkpoint and generates HTML, CSV, and JSON reports. No database, Resource Analytics instance, or web server is required.

This is a proof-of-concept utility for customer evaluation. It is not an Oracle-supported product. It reads replica information; volume creation, replication configuration, IAM changes, and failover remain separate activities.

## 1. Confirm prerequisites

Have the following ready:

- An OCI user or runner identity with access to read the destination replicas. Have your administrator follow [ADMIN-PREREQUISITES.md](ADMIN-PREREQUISITES.md) and review `iam-policy.template.txt`.
- The **destination region identifier** and **destination compartment OCID** for each scope you want to monitor. These are where the replicas reside, which may differ from the source volumes' region.
- Existing block volume replication, or a planned replication that will be enabled after monitoring starts. The package does not provision resources.
- Python 3.10+ and an authenticated OCI CLI. OCI Cloud Shell normally includes both.
- A writable local directory for reports and the persistent checkpoint.

For an initial supervised evaluation, use Cloud Shell. For continuous monitoring, use a persistent host with your operations team's scheduler or service supervisor; see [README.md](README.md#how-to-schedule-on-an-existing-host). This ZIP does not install an always-running service or provide a Deploy to Oracle Cloud button.

If you want to preview the reports without accessing OCI resources, use the optional demonstration at the end of this guide.

## 2. Extract the package

Download `oci-block-replication-monitor-1.0.2.zip` and its `.sha256` file from [GitHub Releases](https://github.com/piyushbothra/oci-block-replication-monitor/releases/latest). Select the named package asset rather than the automatically generated source ZIP.

In OCI Console, open **Developer tools → Cloud Shell**, then use **Cloud Shell Menu → Upload** to upload `oci-block-replication-monitor-1.0.2.zip` to your Cloud Shell home directory.

Run these commands. Use a fresh extraction directory for the first setup; adjust the ZIP filename if your browser renamed it.

```sh
# Upload both the ZIP and its .sha256 file to your home directory.
cd ~
sha256sum -c oci-block-replication-monitor-1.0.2.zip.sha256
unzip ~/oci-block-replication-monitor-1.0.2.zip -d ~/oci-replication-monitor
cd ~/oci-replication-monitor/oci-block-replication-monitor-1.0.2
python3 --version
oci --version
```

Continue only if the checksum reports `OK`. On macOS, use `shasum -a 256 -c oci-block-replication-monitor-1.0.2.zip.sha256` instead.

On another host, extract the ZIP into your chosen installation directory and follow the dependency and authentication instructions in `README.md`.

## 3. Set the destination scope

Run the following and answer its two prompts. It creates `config.json` without overwriting an existing file:

```sh
python3 -c 'import json
from pathlib import Path
region = input("Destination region (example: us-ashburn-1): ").strip()
compartment = input("Destination compartment OCID: ").strip()
config = {"scopes": [{"region": region, "compartment_id": compartment}], "data_directory": "./data", "poll_seconds": 60, "auth": "auto"}
with Path("config.json").open("x", encoding="utf-8") as output:
    json.dump(config, output, indent=2)
print("Created config.json")'
```

For multiple destination regions or compartments, add a scope for each one in `config.json`; see `config.example.json` and the configuration reference in `README.md`. Child compartments are not discovered automatically. Omitting an availability-domain filter includes all availability domains returned within that destination region and compartment.

`auth: "auto"` uses your existing CLI authentication, including Cloud Shell. For an authorized Compute runner using an instance principal, set `auth` to `instance_principal`. The administrator guide describes that alternative.

## 4. Verify collection

```sh
python3 replication_monitor.py --config config.json --check-config
python3 replication_monitor.py --config config.json --once
```

The first command validates the local configuration without calling OCI. The second checks live collection. Look for `"scan_ok": true`, then confirm that the expected replicas appear in the report. Successful collection does not mean every replica is healthy. A successful empty inventory also needs investigation if you expected replicas.

For `NotAuthenticated`, refresh the selected identity's authentication using your normal sign-in process. For `NotAuthorizedOrNotFound`, check the destination region and compartment and ask your administrator to verify access. See the troubleshooting table in `README.md` for other results.

## 5. Start monitoring

```sh
python3 replication_monitor.py --config config.json --watch 2>&1 | tee -a monitor.log
```

The default interval is 60 seconds. Leave Cloud Shell connected during a supervised evaluation. Press **Ctrl+C** to stop the foreground command. To resume, run the same command with the same configuration and `data` directory.

You can monitor existing AVAILABLE replicas immediately. Their initial-sync duration is `unknown_preexisting` if the checkpoint never observed them provisioning; current status and sync information are still reported.

To measure initial synchronization for a planned replication, start the collector before enabling that replication through your normal OCI process. The expected progression is:

1. The replica appears as `PROVISIONING`; initial-sync tracking is `tracking`.
2. OCI reports `AVAILABLE`; tracking becomes `observed`, and completion observations and elapsed bounds are saved.
3. Later runs preserve those completion fields while updating current telemetry.

The HTML result **Initial sync captured** means this checkpoint saw provisioning followed by availability. The duration is displayed as a range in minutes. **Transferred at first completion check (GB)** is the saved OCI cumulative counter from that check; it can include changes copied before the check and is not an exact initial-sync size. **Source volume capacity (GB)** is allocated size, a different measurement. Missing values are not replaced by later totals. See [upgrade instructions](README.md#upgrading-from-version-100) if you already have a version 1.0.0 checkpoint.

The elapsed bounds measure replica creation to observed availability. Collection gaps widen the uncertainty. They are not exact internal transfer start/end times, a completion ETA, or application RTO. A sync-age graph's first data point is not used as the completion event. Application RTO requires a separate recovery drill.

## 6. View and retain your results

The default `data/` directory is beside `config.json`:

| File | Purpose |
| --- | --- |
| `data/report.html` | Readable dashboard snapshot |
| `data/report.csv` | Latest observations for spreadsheet analysis |
| `data/report.json` | Latest observations and collection status for integration |
| `data/checkpoint.json` | Saved initial-sync results and latest state, reused after restart |
| `monitor.log` | Console output captured by the command above |

Reports are regenerated after each scan; they do not refresh themselves in a downloaded browser tab. Check `generated_at` and collection status when reading a report. Times are UTC. Null transfer values mean OCI has not reported a value; they are distinct from reported zero.

In Cloud Shell, use **Menu → Download** and enter this path relative to your home directory:

```text
oci-replication-monitor/oci-block-replication-monitor-1.0.2/data/report.html
```

Use the same process for CSV or JSON. Open the downloaded HTML in your local browser. On a persistent host, retrieve reports through your approved file-transfer process.

Retain and back up the checkpoint. It stores completed initial-sync observations and the latest state, not every historical poll. Reports are overwritten with the latest snapshot; retain dated exports if you need report history. Change `data_directory` in `config.json` to choose a different persistent **local** directory; relative paths resolve beside the configuration file. Use only one writer for a data directory.

For Cloud Shell, review the administrator guide's session-region and storage notes before relying on files across sessions. For continuous operations, assign an owner for the persistent runner, authentication, checkpoint backup, log rotation, and detection of missed scans. Health statuses in reports do not automatically send notifications.

## Optional: preview with synthetic data

```sh
python3 replication_monitor.py --demo
```

Download `oci-replication-monitor/oci-block-replication-monitor-1.0.2/demo-output/report.html` using the same Cloud Shell Download action. Every resource is labelled **SYNTHETIC DEMO**. Live configuration and OCI access are not used. To repeat the demonstration, choose a fresh directory with `--demo-output demo-output-2`.

## Optional: collect troubleshooting information

If your implementation contact requests diagnostics, stop the foreground collector before packaging a consistent snapshot. From the extracted package directory, run:

```sh
python3 -c 'from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
files = ["data/report.html", "data/report.csv", "data/report.json", "data/checkpoint.json", "monitor.log"]
z = ZipFile("monitor-diagnostics.zip", "w", ZIP_DEFLATED)
[z.write(name) for name in files if Path(name).is_file()]
z.close()
print("Created monitor-diagnostics.zip")'
```

If you customized `data_directory`, adjust the paths in that command. Download `oci-replication-monitor/oci-block-replication-monitor-1.0.2/monitor-diagnostics.zip` and review it before sharing through your agreed support channel. Reports contain resource names and OCIDs. Do not include `.oci` directories, signing keys, session tokens, or other credential files. The package does not transmit diagnostics automatically.

Provide the Python/OCI CLI versions, destination region, issue time with timezone, expected behavior, and observed error. An implementation contact and operational support arrangement must be agreed separately; this evaluation utility does not create an Oracle support entitlement or ticket.

See [VALIDATION.md](VALIDATION.md) for the recorded tests and their limits. Stopping or removing the collector leaves your OCI volumes and replication settings unchanged.
