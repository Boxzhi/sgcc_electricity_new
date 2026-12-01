# Luxe SGCC Electricity — migration contract

Status: design only; not approved for production deployment.
Upstream baseline: b33799903381d244da2f2790c6f4fc74b21cb229 (ARC-MX/sgcc_electricity_new).
Target: v1.0.0-preview.1.

## Compatibility requirements

- Keep all existing HA entity IDs and compatible attributes, including period metadata.
- Preserve old add-on user options locally. Never commit real options, credentials, tokens, databases or caches.
- Keep existing SQLite database and table formats (daily<user_id>, data<user_id>), daily history, extended monthly/yearly records and retention setting.
- Existing deployment uses DB_TYPE=sqlite and DB_NAME=../config/sgcc/sgcc_usage.db (resolves to /config/sgcc/sgcc_usage.db in the current container layout). Verify actual mapping before cutover. Explicitly expose DB_TYPE in the new add-on schema.
- Upstream scripts/const.py and scripts/sensor_updator.py use /data/sgcc_cache.json in Docker. Preserve original timestamp and all account fields; old timestamps may already have been changed by legacy republishing and must not be represented as verified acquisition timestamps.
- Copy only necessary private data; inspect actual legacy files locally. The Supervisor owns options.json; import through a supported configuration mechanism, not arbitrary writes into a running Supervisor-managed directory.
- Do not assume identical slugs from distinct repositories share options or private data.

## Cutover

1. Install candidate without enabling autostart or starting production writes. Test with synthetic or isolated fixture data and a fake HA endpoint; no production grid login.
2. Verify the legacy configuration keys and effective database path locally, without exposing secret values.
3. Stop the legacy add-on before any production cutover. Preserve the installed legacy add-on and its settings. Make a Supervisor backup including its private data, plus a consistent SQLite backup (SQLite backup API; includes committed WAL data). Verify integrity and record table counts / logical content fingerprints.
4. Transfer validated options locally to the new add-on, preserving supported legacy settings. Import a validated copy of the cache into its private data. Do not start if migration inputs are incomplete. Do not overwrite the production database or original cache.
5. Start candidate only after old writer is stopped. Initial recovery must not log in to SGCC, write history, reset cache timestamps or emit duplicate balance notifications. Restore entity IDs from cached data with original periods. No missing value may be invented.
6. Check both accounts, SQLite integrity and logical record counts before allowing scheduled collection. Verify HA-only restart recovery and normal collection afterwards. Only then enable autostart.
7. Rollback: stop candidate first, preserve the current DB and candidate logs, start old version with original settings. Restore DB backup only after diagnosis and explicit decision to avoid losing post-cutover data.

## Recovery and release gates

- Separate local replay from network collection. A failed HA request must not trigger grid login. A missing/invalid cache must not fabricate values.
- A restart/reconnect should replay expected missing or stale entities once HA is ready; objective 5–15 seconds after API readiness, measured in the real environment. Retain periodic integrity check. Distinguish HTTP 404 from transport/auth failures and require successful POST response.
- Restore stale data using original period metadata; do not relabel past month/year data as current. Serialize replay and normal publishing. Preserve account exclusions.
- Upstream Docker workflow currently pushes to upstream image namespaces and force-with-lease pushes master. Do not run it on this fork for release. Replace with isolated read-only CI and own GHCR release workflow with explicit publishing conditions; no forced master pushes.
- Test migration, cache validity, HTTP failures, reconnect, partial entities, month/year boundaries, concurrent tasks, unchanged data, and DB compatibility before any production release. No production settings or data in fixtures.
