# Offline migration helper (development only)

Do not run on the production HA environment yet. Python >=3.11 is required. Use locally accessible files extracted from a verified Supervisor backup, or stopped add-on private data. Never use a public directory, including /config/www, for the bundle. The bundle contains secrets; its permissions are 0700/0600 on POSIX. Keep it local and protected.

Prepare: python tools/luxe_migration.py prepare --options OLD_OPTIONS --cache OLD_CACHE --database OLD_DB --output NEW_PRIVATE_DIRECTORY

The tool copies options and cache byte-for-byte, validates the known legacy schema, and creates a read-only-source SQLite backup including committed WAL transactions. Only the backup copy is finalized in DELETE journal mode so that read-only migration mounts never need WAL/SHM sidecars; the source journal mode is unchanged. Existing targets are not overwritten. The manifest contains checksums and aggregate counts, not acquisition-time assertions. The original database remains in place.

After the new add-on is installed and stopped, apply the options through a supported Supervisor mechanism (to be integrated and verified in the HA deployment stage). Do not overwrite Supervisor-managed options.json directly.

Import: python tools/luxe_migration.py import-cache --bundle PRIVATE_BUNDLE --candidate-options CANDIDATE_OPTIONS --target-dir CANDIDATE_PRIVATE_DATA

The import verifies the bundle checksums, matches legacy options, then atomically installs the cache without replacing a differing existing cache. It does not apply options, modify the database, start the add-on, publish HA states or contact SGCC. The caller must verify that the target is the stopped candidate's private directory and the original writer is stopped before cutover. The candidate startup gate can import the bundle from the read-only app_config mount (/migration_input/migration). Actual HA OS access and supported Supervisor configuration import still need verification in stage 10. Future candidate-specific options must be coordinated with this validator.

Tests: python -m unittest discover -s tests -v

Use synthetic fixtures only. Retain the original installed add-on for rollback. Production rollout is blocked until the runtime recovery and migration gates have passed.
