# v1.0.1 entity lifecycle — development candidate

The add-on owns only the exact SGCC REST entity prefixes and validated cache account suffixes. On normal stop, the independent lifecycle worker stops heartbeat publication, drains the recovery publisher, sends an offline heartbeat, and marks existing owned entities unavailable. Optional entities are not created merely to invalidate them. Numeric amount_due is removed while unavailable. No cache, DB or collection logic is changed. On restart the first successful heartbeat requests cache-only recovery; the existing WebSocket and periodic repair also remain enabled.

## Independent HA guard

An exited process cannot invalidate its own states after SIGKILL or while HA is unreachable. The companion custom integration under custom_components/luxe_sgcc_guard enforces availability inside HA Core without any access token, network endpoint or database access. It uses a fixed user-configured suffix allowlist. The heartbeat is reported every 10 seconds independently of the grid collector, without changing the state or attributes unless the session or account set changes. The guard reads HA's server-side last_reported timestamp (requires HA Core with last_reported support), rather than manufacturing a state change for every heartbeat. It checks heartbeat state/age and the intersection of the declared active IDs with the configured allowlist on state changes and every 5 seconds. A missing/offline heartbeat invalidates immediately on a guard check; a silent loss expires at 35 seconds plus up to 5 seconds polling latency (when HA Core is responsive). On connection recovery the add-on replays the cache.

Install the companion only together with v1.0.1 after reviewing the release and backing up HA configuration. Copy its folder into /config/custom_components and add to configuration.yaml:

```yaml
luxe_sgcc_guard:
  account_suffixes:
    - "5282"
    - "3142"
```

The suffixes above are illustrative; configure exact managed account suffixes, and never include other installations' accounts. Restart Core once after configuration validation. Without the guard, normal stop cleanup is best effort; abnormal exit or loss of connectivity may leave old states in HA. Do not deploy the guard with v1.0.0, which has no heartbeat. This is not an automatic config modification and does not install any new integration on users' HA instances.

The heartbeat is an additional diagnostic REST state. No card, Nexora, SQL history or existing entity ID is changed. Existing applications must not run concurrently. No claim of instantaneous fault detection under network partitions. Real HA Core lifecycle tests and container signal delivery tests remain required before final acceptance.
