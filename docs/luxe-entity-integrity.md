# Stage 6 — entity integrity and local retries

Check only entities derivable from the cached accounts, respecting ignored IDs and the existing optional sensor rules. Reconcile missing, unavailable, unknown, non-finite, mismatched values and missing or mismatched expected attributes. Do not create entities without cached data. Healthy values and metadata are not rewritten; an existing valid monetary last_reset is retained for unchanged values.

A local 60-second integrity check supersedes the former hourly-only replay, with CACHE_REPUBLISH_INTERVAL retained as an upper bound (integer values of 1 minute or greater therefore resolve to 60 seconds). On failure, retry at 5, 10, 20, 40 and then 60 seconds; repeated reconnect signals do not bypass failure backoff. Successful checks restore normal cadence. This also provides a REST fallback if WebSocket is unavailable.

A payload-specific POST 400/422 failure does not stop other entities or accounts during replay; transport, authentication and server failures abort the pass. A partial pass remains unsuccessful and is retried; already healthy entities are skipped. HA REST redirects are disabled. No new grid collection or database writes.

This stage still uses the main scheduler thread for publishing. Concurrent collection/recovery and further logging improvements are stage 7; actual restore latency and production migration are not verified here.
