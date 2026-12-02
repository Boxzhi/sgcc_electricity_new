"""Keep SGCC REST-created states unavailable independently of the app process."""
from datetime import timedelta
import voluptuous as vol

from homeassistant.const import STATE_UNAVAILABLE, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.util import dt as dt_util

from .policy import HEARTBEAT, configured_ids, active_ids, unavailable_attributes, needs_invalidation

DOMAIN = "luxe_sgcc_guard"
CONFIG_SCHEMA = vol.Schema({
    DOMAIN: vol.Schema({
        vol.Required("account_suffixes"): vol.All(
            cv.ensure_list, [vol.All(cv.string, vol.Match(r"^[0-9]{4}$"))], vol.Length(min=1)
        )
    })
}, extra=vol.ALLOW_EXTRA)


async def async_setup(hass, config):
    settings = config[DOMAIN]
    ids = configured_ids(settings["account_suffixes"])

    @callback
    def enforce(_event=None):
        active = active_ids(hass.states.get(HEARTBEAT), dt_util.utcnow(), ids)
        for entity_id in ids - active:
            state = hass.states.get(entity_id)
            if needs_invalidation(state):
                # The SGCC entities are REST-created state objects, not
                # integration-owned entities. No database or cache is touched.
                hass.states.async_set(entity_id, STATE_UNAVAILABLE,
                                      unavailable_attributes(state))

    cancel_states = async_track_state_change_event(hass, [HEARTBEAT, *sorted(ids)], enforce)
    cancel_timer = async_track_time_interval(hass, enforce, timedelta(seconds=5))

    @callback
    def cleanup(_event):
        cancel_states()
        cancel_timer()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, cleanup)
    enforce()
    return True
