"""Pure availability policy; no Home Assistant imports."""
from datetime import timedelta
import re

HEARTBEAT = "sensor.luxe_sgcc_runtime"
TIMEOUT = timedelta(seconds=35)
PREFIXES = (
    "sensor.electricity_charge_balance", "sensor.last_electricity_usage",
    "sensor.yearly_electricity_usage", "sensor.yearly_electricity_charge",
    "sensor.month_electricity_usage", "sensor.month_electricity_charge",
    "sensor.month_valley_usage", "sensor.month_flat_usage",
    "sensor.month_peak_usage", "sensor.month_tip_usage", "sensor.prepay_balance",
)


def configured_ids(suffixes):
    if not suffixes or any(not re.fullmatch(r"[0-9]{4}", s) for s in suffixes):
        raise ValueError("Configure the exact four-digit account suffixes")
    return {f"{prefix}_{suffix}" for prefix in PREFIXES for suffix in suffixes}


def online(heartbeat, now):
    if heartbeat is None or heartbeat.state != "online":
        return False
    try:
        # HA updates last_reported even when state and attributes are unchanged.
        age = now - heartbeat.last_reported
        return timedelta(0) <= age < TIMEOUT
    except (TypeError, AttributeError):
        return False


def active_ids(heartbeat, now, configured):
    if not online(heartbeat, now):
        return set()
    values = heartbeat.attributes.get("managed_entities")
    if not isinstance(values, (list, tuple)) or any(not isinstance(v, str) for v in values):
        return set()
    return configured.intersection(values)


def unavailable_attributes(state):
    attrs = dict(state.attributes)
    attrs.pop("amount_due", None)
    return attrs


def needs_invalidation(state):
    return state is not None and (
        state.state != "unavailable" or "amount_due" in state.attributes
    )
