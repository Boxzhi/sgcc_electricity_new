# Stage 7 — runtime isolation

The scheduler/browser/SQLite acquisition stays on its original thread; a single dedicated recovery worker owns HA REST publishing in the production path. Each collected account atomically commits its cache and signals the worker without HA REST dependencies. The WebSocket monitor remains independent. The worker checks its shutdown flag and coalesces triggers with the existing retry controller.

A shared process lock serializes atomic cache commits and each entity GET/POST pair. A generation check before every publication aborts a superseded snapshot; no older snapshot may write after a newer generation is committed by this process. The lock can briefly delay cache commits during one local HA request pair, not during entire grid collection. This does not support multiple add-on processes writing the same cache/database. Stop the old add-on at cutover.

A failed cache commit preserves the original file, does not signal the publisher or send notification. Corrupt cache is preserved and requires explicit local repair; no silent discard. The collector suppresses duplicate notification attempts per account per scheduled run and isolates notifier exceptions. Existing notification behavior across separate scheduled runs is retained; no persistent cross-restart delivery guarantee.

HA request connect/read timeouts are bounded (3/5 seconds GET, 3/8 seconds POST). Requests timeouts are not a total wall-clock deadline. Notification HTTP calls now have timeouts and reject redirects. Normal healthy checks stay at debug level. Known configured secrets and full 13-digit account identifiers are redacted from the application stdout formatter; diagnostic screenshots, third-party output and arbitrary unknown personal data are not guaranteed sanitized. Never share raw diagnostic files.

SIGTERM/SIGINT request cooperative shutdown; browser and Playwright cleanup are in a finally block on the collector thread. A running browser operation may still need to finish before shutdown. No guarantee of graceful exit after forced container termination. Actual HA restore time and production migration are still release gates.
