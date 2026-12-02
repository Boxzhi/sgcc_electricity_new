"""Actual HA Core state machine, state-change subscriptions, and elapsed timer."""
import asyncio
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from homeassistant.core import HomeAssistant
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from custom_components.luxe_sgcc_guard import async_setup, CONFIG_SCHEMA, DOMAIN
from custom_components.luxe_sgcc_guard.policy import HEARTBEAT, configured_ids


async def main():
    with tempfile.TemporaryDirectory() as directory:
        hass = HomeAssistant(directory)
        config = CONFIG_SCHEMA({DOMAIN: {"account_suffixes": ["5282", "3142"]}})
        managed = configured_ids(["5282", "3142"])
        a = "sensor.electricity_charge_balance_5282"
        b = "sensor.last_electricity_usage_3142"
        unrelated = "sensor.electricity_charge_balance_9999"
        missing = "sensor.month_peak_usage_5282"
        attrs = {"unit_of_measurement": "CNY", "amount_due": 3, "last_reset": "2026-10"}
        heartbeat_attrs = {"session": "fixture", "managed_entities": sorted(managed)}

        async def settle():
            await asyncio.sleep(0.1)

        hass.states.async_set(a, "20", attrs)
        hass.states.async_set(b, "2.5")
        hass.states.async_set(unrelated, "99")
        assert await async_setup(hass, config)
        await settle()
        assert hass.states.get(a).state == "unavailable"
        assert "amount_due" not in hass.states.get(a).attributes
        assert hass.states.get(a).attributes["last_reset"] == "2026-10"
        assert hass.states.get(b).state == "unavailable"
        assert hass.states.get(unrelated).state == "99"
        assert hass.states.get(missing) is None

        hass.states.async_set(HEARTBEAT, "online", heartbeat_attrs)
        hass.states.async_set(a, "20", attrs)
        hass.states.async_set(b, "2.5")
        await settle()
        assert hass.states.get(a).state == "20"
        first = hass.states.get(HEARTBEAT)
        reported = first.last_reported
        updated = first.last_updated
        hass.states.async_set(HEARTBEAT, "online", heartbeat_attrs)
        await settle()
        second = hass.states.get(HEARTBEAT)
        assert second.last_reported > reported
        assert second.last_updated == updated
        print("HA identical heartbeat updates last_reported only: PASS", flush=True)

        hass.states.async_set(HEARTBEAT, "offline", heartbeat_attrs)
        await settle()
        assert hass.states.get(a).state == "unavailable"
        assert hass.states.get(b).state == "unavailable"
        print("HA explicit offline invalidation: PASS", flush=True)

        hass.states.async_set(HEARTBEAT, "online", heartbeat_attrs)
        hass.states.async_set(a, "20", attrs)
        hass.states.async_set(b, "2.5")
        await settle()
        assert hass.states.get(a).state == "20"
        started = time.monotonic()
        while time.monotonic() - started < 45:
            if hass.states.get(a).state == "unavailable":
                break
            await asyncio.sleep(0.2)
        elapsed = time.monotonic() - started
        assert 34 <= elapsed <= 43, elapsed
        assert hass.states.get(a).state == "unavailable"
        assert hass.states.get(b).state == "unavailable"
        print(f"HA silent heartbeat expiry: PASS ({elapsed:.2f}s)", flush=True)

        # Late stale write after timeout must be blocked.
        hass.states.async_set(a, "123", attrs)
        await settle()
        assert hass.states.get(a).state == "unavailable"
        hass.states.async_set(HEARTBEAT, "online", {"session":"next", "managed_entities":sorted(managed)})
        hass.states.async_set(a, "20", attrs)
        hass.states.async_set(b, "2.5")
        await settle()
        assert hass.states.get(a).state == "20"
        assert hass.states.get(b).state == "2.5"
        assert hass.states.get(unrelated).state == "99"
        assert hass.states.get(missing) is None
        print("HA restart recovery, late-write blocking and account isolation: PASS", flush=True)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        await settle()


if __name__ == "__main__":
    asyncio.run(main())
