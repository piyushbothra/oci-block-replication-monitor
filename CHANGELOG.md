# Changelog

## 1.0.0 — 2026-12-05

First release of the OCI Block Volume Replication Monitor.

- Read-only, paginated discovery of block volume replicas in configured destination regions and compartments.
- Initial-sync elapsed bounds in minutes, with replica creation and first-seen-complete timestamps.
- Saved cumulative transferred GB at the first captured completion check, separate from current cumulative transfer and source volume capacity.
- Local checkpoint persistence and HTML, CSV, and JSON reports.
- Step-by-step setup instructions, administrator/IAM prerequisites, synthetic example reports, and documented validation limits.

This utility does not configure replication, perform failover, or measure application RTO.
