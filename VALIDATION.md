# Validation record — version 1.0.0

This record separates automated verification, synthetic demonstration, and live OCI checks. All three live initial-sync lifecycle transitions, nonzero destination transfer reporting, and preservation of all three completion results in a fresh monitor run were verified on 2026-12-02 at 16:04:37 UTC.

## Automated verification

The standard-library unittest suite contains 41 tests. It covers:

- PROVISIONING followed by AVAILABLE, with checkpoint reloads and an immutable first-completion result.
- Existing AVAILABLE/ACTIVATING replicas, unknown lifecycle states, null sync timestamps, and provisioning despite a populated sync timestamp.
- 250 replicas across three API pages, repeated pagination tokens, duplicate entries, malformed responses, and failure after an earlier successful page.
- Collection gaps widening the observed duration range, clock rollback, and future/malformed timestamps.
- Missing replicas and explicit expected-replica allowlists, removed scopes, replacement replica IDs, and rejected overlapping scopes.
- Null/zero/reset transfer counters, correct observation intervals, faulty/overdue/high-age status reporting.
- HTTP 401 without retry, HTTP 429 retry, bounded timeout retries, and OCI ServiceError output on either stdout or stderr.
- Failed scans preserving historical completion observations and last good values while removing fresh-sync-age reporting.
- Corrupt checkpoint rejection, competing local writers, HTML escaping, and CSV formula neutralization.
- Complete subprocess invocation through a simulated OCI CLI, restart between scans, and exit/report behavior on subsequent authentication failure.
- Offline demonstration refusing to overwrite an existing checkpoint.
- Exact documented Bash watch command preserving a startup failure exit code while logging the error.
- Guided configuration creation and repeat-run protection with a helpful message and unchanged file contents.
- Runnable demo commands appearing before live-access prerequisites in both guides, without configuration or OCI access.
- Immutable completion-counter persistence across restarts and failed scans, zero versus unknown, missing counters not being backfilled, and readable HTML duration ranges and timestamp labels.

Command:

```sh
python3 -m unittest discover -s tests -v
```

Development verification was performed on macOS with Python 3.14.4. The code targets Python 3.10+. The optional container targets Python 3.12, but was not built because a container runtime was unavailable. Windows locking is implemented but was not run on Windows.

The release ZIP was also extracted into a clean temporary directory. The offline demo and all 41 tests passed from that extracted copy. Archive integrity and an allowlist of release files were checked; live configuration, real lab resource identifiers, profile names, credentials, and runtime checkpoints are excluded.

## Synthetic demonstration

Run `python3 replication_monitor.py --demo`. The generated example contains two clearly labelled synthetic resources. It is not an OCI benchmark or real resource data. The new replica is first observed provisioning at +1 minute and available at +3 minutes, giving observed elapsed bounds of 60–180 seconds from replica creation. A fourth-minute scan preserves those original completion fields and reports the transfer-counter difference over its observation interval.

## Live OCI access check

The installed official OCI CLI 3.81.0 was used for a read-only ListBlockVolumeReplicas request against the existing lab destination compartment. OCI returned HTTP 404 `NotAuthorizedOrNotFound`. The monitor produced an incomplete-scan report and exited with code 2; it did not report an empty successful inventory or a healthy replica. No IAM policy was changed.

This establishes the access-failure path and use of the intended live endpoint. It does **not** establish successful enumeration, a completed live initial sync, or the sufficiency of the supplied IAM policy in another tenancy. The pinned installation/container dependency is OCI CLI 3.97.1; a clean installation of that pin was not performed in this environment. A suitable existing CLI can be used without installing it.

A subsequent read of the signed-in lab Console showed the earlier test replica AVAILABLE, with a reported last-sync timestamp. The packaged monitor was not running during that earlier transition, so its initial duration was not recovered or inferred.

## Validation scope

The release was verified with all 41 automated tests, the offline demonstration, clean ZIP extraction, and local rendering of a saved lab checkpoint. Distributed files were checked for organization-specific naming and sensitive lab data.

The initial-sync collector was live-tested on 2026-12-02 during development, before the final report wording and saved completion-counter field were added. The current immutable completion-counter field is verified by simulated API responses and restart tests; the final release has not captured a new live provisioning-to-available transition. The saved development checkpoint has no frozen completion counter, and local rendering correctly leaves that field unknown instead of substituting a later cumulative total.

## Successful live execution — 2026-12-02

The development collector source was transferred to the existing authenticated OCI Cloud Shell and verified by SHA256 before execution. The runtime was Python 3.12.15 and OCI CLI 3.96.2 / SDK 2.191.0. No IAM, credential, or network policy change was made.

The monitor completed a successful baseline scan at 15:36:15.486918 UTC before creation of three 50 GiB Balanced volumes in Phoenix AD 1, each with a replica in a different Ashburn AD. One scope without an availability-domain filter discovered the three new replicas and the earlier existing replica: four replicas in one API list page per scan. New replicas were first captured provisioning at 15:37:15 UTC; the earlier AVAILABLE replica correctly remained `unknown_preexisting`.

The following results are replica-creation-to-observed-availability bounds. They describe observed API lifecycle visibility and a nominal 60-second poll interval, not exact backend copy duration or application RTO.

| Destination | Replica creation (UTC) | First AVAILABLE observation (UTC) | Observed elapsed bounds |
| --- | --- | --- | --- |
| Ashburn AD 1 | 15:36:19.768 | 16:03:15.376078 | 1555.616982–1615.608078 seconds |
| Ashburn AD 2 | 15:36:25.848 | 15:44:15.221652 | 409.196797–469.373652 seconds |
| Ashburn AD 3 | 15:36:25.722 | 15:43:15.044797 | 349.554027–409.322797 seconds |

At 15:52:19 UTC, a fresh monitor process loaded a copy of the real checkpoint in a separate directory and performed another successful live API scan. Both completed replicas retained their original creation time, first-availability observation, last provisioning observation, and elapsed bounds. The original background collector continued independently through a Console reload and terminal connection interruptions.

The AD 2 and AD 3 volumes were empty. Their transferred-GB fields changed from null while provisioning to reported zero when available. Null remained unknown in the monitor. On the AD 1 source, 1,073,741,824 bytes of random test data were written to an explicitly verified new disk and a full source readback matched SHA256. The write completed at 15:57:10 UTC, during the replica's provisioning period. At 16:03:15 UTC the monitor first observed this replica AVAILABLE with cumulative transferred GB equal to 1. These were different lab scenarios, not a controlled throughput comparison or a performance guarantee.

After all three replicas completed, the original test collector stopped. At 16:04:37 UTC, a fresh process loaded the original saved checkpoint and performed another successful live list scan. Assertions verified that all three replicas were AVAILABLE, all three initial-sync results were tracked, every saved completion field was unchanged, the source write/readback was verified, and a destination replica reported a nonzero cumulative transfer total. The raw list response, final report/checkpoint, full observation history, and assertion result were downloaded for independent inspection. Both temporary test collectors then exited.

This verifies nonzero destination API counter reporting; it does not verify a destination payload checksum or application recovery. The first non-null cumulative value was 1 GB, so the null-to-1 interval correctly remained unknown. A positive delta between two previously known nonzero live counters was not exercised; delta behavior is covered by automated tests.

Lab resource identifiers, actual reports, creation records, source-write verification, and restart verification are retained separately from the release archive. The live checks exercised the read-only collector; the resource-creation and write helpers are lab-only and are not distributed in the release ZIP.

Earlier Console/API inspection in the lab independently showed a replica in PROVISIONING with a null last-sync timestamp and null transferred-GB field, while the Console displayed 0 GB and sync-age metric points. This observation informed null handling and readiness gating. It is not used as a fabricated completed-sync fixture.

## Remaining live acceptance checks

With a runner already authorized for the destination compartment:

1. If end-to-end data recovery is in scope, activate a separate test volume from a replica and verify the destination payload checksum. Application RTO requires a recovery drill. Neither was performed in this monitoring test.
2. If operational transfer-rate/delta behavior needs live validation, write another known payload after a known cumulative baseline and compare later counters and observation intervals. Do not expect this coarse counter to equal exact logical file size or exact bytes on the wire.
3. Test successful live collection with more than one list page when such an inventory is available. Pagination of 250 replicas across three pages was verified with simulated CLI responses.
4. Test a live authorized-to-denied-to-authorized sequence with a disposable runner identity, without changing operational collector permissions. Failure behavior and historical preservation are covered by automated tests; the restricted local profile also returned the expected live failure report.
5. If using the optional container, build it in the target environment and verify authentication, UID 10001 data-volume permissions, persistent restart behavior and graceful shutdown.

Run live tests on approved lab resources. This package does not provision those resources or apply policies. Once a live replica was already AVAILABLE before this checkpoint observed it, its original initial-sync duration remains unknown.
