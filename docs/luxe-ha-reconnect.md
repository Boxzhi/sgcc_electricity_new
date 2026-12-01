# Stage 5 — HA reconnect monitor

Authenticate to the configured HA WebSocket endpoint using the existing HASS_TOKEN; preserve HTTPS verification and reject redirects. Confirm get_config.state == RUNNING before requesting replay. Send an application heartbeat every 5 seconds. On connection failure retry with capped exponential backoff (1–10 seconds), with a 60-second delay on explicit authentication rejection. No secrets in monitor logs.

Connection monitoring runs in an independent daemon thread. A bounded, coalescing signal requests replay on the existing scheduler thread; the monitor does not publish or collect grid data. Startup waits for readiness before requesting the initial replay. The existing 60-minute periodic cache task remains a fallback.

This stage does not guarantee 5–15 second restoration during a long synchronous grid collection or HA REST timeout. Subsequent stages must separate publishing from long collection, add robust retries and validate actual HA restart recovery. No production settings or storage changes.
