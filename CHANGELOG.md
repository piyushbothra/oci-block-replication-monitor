# Changelog

## 1.0.0 — 2026-12-05

Initial customer evaluation release.

- Read-only, paginated discovery of block volume replicas in configured destination regions and compartments.
- Initial-sync elapsed bounds in minutes, with replica creation and first-seen-complete timestamps.
- Saved cumulative transferred GB at the first captured completion check, separate from current cumulative transfer and source volume capacity.
- Local checkpoint persistence and HTML, CSV, and JSON reports.
- Customer setup instructions, administrator/IAM prerequisites, synthetic example reports, and documented validation limits.

This evaluation utility does not configure replication, perform failover, or measure application RTO.
