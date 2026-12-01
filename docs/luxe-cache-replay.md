# Stage 4 — independent cache replay

- Startup and periodic replay are cache-only. Missing, expired, damaged cache and HA failures never trigger a grid login. An empty installation waits for the next scheduled acquisition; there is no new startup fetch.
- The existing twice-daily acquisition schedule and retry behavior remain unchanged.
- Replay does not update cache timestamps, write the history database or call the balance notifier.
- Previous caches retain their stored reference timestamp (legacy versions could already have overwritten it; it is not verified acquisition time). Explicit source month/year metadata wins when present; other monthly/yearly labels are inferred using the original reference date and the legacy rules, not the replay date. The actual source periods of legacy entries without explicit metadata cannot be guaranteed.
- A GET 404 is a missing entity; other HTTP/transport failures are not. POST must return HTTP 200/201 to be counted as successful. This is not yet the WebSocket reconnect or complete integrity monitor.
- No changes to database schema or login/data collection source. Actual HA restart latency remains unverified.
