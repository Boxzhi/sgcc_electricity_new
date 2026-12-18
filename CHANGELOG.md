# Luxe SGCC Electricity

## v1.0.4

- Accept the optional v1.0.3 `last_fetched_at` cache field during migration/startup validation. Share the cache field schema with runtime replay; malformed optional timestamps are omitted from entity attributes without changing stored data.
- Log safe migration-specific diagnostic reasons while preserving the fail-closed checks for options, cache metrics, account mapping and database integrity.
- Cover real cache writes followed by active startup, old/new cache compatibility, and native container stop/start with the new field. No re-migration, database changes or entity ID changes are required.

## v1.0.3

- Record the actual successful balance fetch time in `last_fetched_at`; cache replay preserves that timestamp.

## v1.0.1

- Bind existing SGCC REST states to application lifecycle: stop marks existing managed states unavailable, start restores from the unchanged local cache.
- Optional HA Core companion guard enforces missing/offline/expired heartbeat independently, including abrupt termination. Required for crash/network-failure coverage.
- Stable heartbeat attributes; HA last_reported is used for timeout. No extra SGCC login or SQLite writes for lifecycle operations.
- Same options, private cache, migration marker, database and entity IDs as v1.0.0.
- Candidate must pass actual HA Core guard and native Docker stop/start tests before promotion. Actual HA OS deployment still requires acceptance.

## v1.0.0

- Stable packaging of the verified preview.1 runtime; collection, recovery, cache and database code are unchanged.
- Same add-on slug, image repository, options schema, SQLite path and verification marker format. Existing active installations do not require the original migration bundle to start.
- Added preview-to-stable upgrade regression and native container smoke test. Version manifest is made publicly available before the store branch is advanced.
- Preview production acceptance on one HA OS amd64 deployment (2026-12-01/02): all 17 legacy options migrated, two accounts and 12 core states consistent, 116 original record keys preserved and 2 new daily rows, no original keys lost. Core restart check observed all entities present 0.32 s after RUNNING was first detected; REST replay had already completed before readiness.
- Scope remains migration from an existing compatible SQLite installation; no fresh-install or MySQL support claimed. Stable in-place upgrade on the actual deployment remains to be checked after release.

## v1.0.0-preview.1 (candidate)

- Independent HA reconnect monitor, entity recovery worker and bounded retry.
- Cache-only recovery; no extra grid login, history writes or balance notification during replay.
- Compatible SQLite schema/path and legacy options; verified migration bundle and startup gate.
- Manual boot, verify/active modes, separate GHCR build and release workflow.
- Native amd64/aarch64 container smoke tests required before publishing.
- Known limitations: migration preview only; real HA OS cutover, grid acquisition and recovery latency not yet validated.

## Upstream changelog (reference)

# Changelog

## [v1.6.8][v1.6.8] - 2025-07-10

### 更换默认浏览器

- 更换默认浏览器，减小系统空间
- 修复v1.6.7出现不能加载网页的情况

## [v1.6.7][v1.6.7] - 2025-07-06

### 添加随机延迟执行

- 默认时间为07:00,19:00 现在改为这个时间随机加减10分钟，避免同时访问....

## [v1.6.4][v1.6.4] - 2025-01-06

### Fixed

- add-on功能优化.

## [v1.6.3][v1.6.3] - 2025-01-05

### Added

- 初步测试了addon功能.

### Fixed

- 修复了一些小bug.

[v1.6.4]: https://github.com/ARC-MX/sgcc_electricity_new/compare/v1.6.3...v1.6.4
[v1.6.3]: https://github.com/ARC-MX/sgcc_electricity_new/releases/tag/v1.6.3
