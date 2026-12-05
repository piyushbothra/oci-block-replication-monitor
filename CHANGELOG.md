# Changelog

## 1.0.2 — 2026-12-05

- Renamed report columns to “Replica creation time (UTC)” and “Initial sync first seen complete (UTC).”
- Clarified that both timestamps belong to the initial replica lifecycle and stay fixed across later syncs.
- Confirmed the distributed solution and documentation use customer-neutral language.

## 1.0.1 — 2026-12-05

- Replaced technical HTML column names and the ambiguous “observed” label with customer-facing descriptions.
- Show initial-sync elapsed time as a range in minutes, together with creation, last provisioning, and first completion check timestamps.
- Save OCI's cumulative transferred-GB counter at the first captured completion. The value is immutable, preserves null versus zero, and is not an exact initial-sync size.
- Accept existing checkpoints without inventing historical completion counters. Added five regression tests covering persistence, legacy checkpoints, null/zero values, and report wording.

## 1.0.0 — 2026-12-04

Initial GitHub customer evaluation release of the collector validated on 2026-12-02.

- Batch discovery of destination block volume replicas, with pagination and bounded retries.
- Initial-sync observation bounds, reported sync age, cumulative transfer counters, and interval deltas.
- Local checkpoint persistence and static HTML, CSV, and JSON reports.
- Customer setup walkthrough, administrator access prerequisites, synthetic examples, and recorded validation limits.

The collector runtime is unchanged from the live-validated package. This release adds GitHub download and setup instructions.
