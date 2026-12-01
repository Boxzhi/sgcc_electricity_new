# Luxe SGCC Electricity v1.0.0-preview.1

Migration preview for the existing SGCC SQLite fix installation. Do not start two writers against the same database or entity IDs.

- Restore cached HA entities after reconnect, with a separate recovery worker and 60-second integrity patrol.
- Retain existing options, entity IDs, cache contents, SQLite path and schema.
- Verify mode permits local entity recovery but no grid collection; active mode requires migration verification.
- Native amd64 and aarch64 images, pinned to the tested commit. No latest tag.
- The release is a prerelease; real HA OS migration, scheduled acquisition and recovery latency require validation.

Install repository (after release and public image validation only):
https://github.com/Boxzhi/sgcc_electricity_new#luxe-release

Read DOCS.md before starting. Keep the original add-on installed for rollback.
