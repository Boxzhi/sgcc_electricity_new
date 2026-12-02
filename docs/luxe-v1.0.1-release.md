# Luxe SGCC Electricity v1.0.1

- Normal application stop marks existing managed SGCC states unavailable; startup restores from the original cache, with unchanged entity IDs.
- SQLite history remains available independently; no cache/database writes and no extra grid collection for stop/start.
- Optional companion HA Core guard (custom_components/luxe_sgcc_guard) provides independent heartbeat expiry for abrupt termination and network failures. Install only after the add-on has been upgraded to v1.0.1.
- Existing v1.0.0 deployments upgrade in place with active mode, unchanged configuration and verification marker. No re-migration.
- See docs/luxe-entity-lifecycle.md for configuration and timing. Normal stop is best effort without the companion; failure detection is not instantaneous.
- Actual production deployment acceptance is still required.
