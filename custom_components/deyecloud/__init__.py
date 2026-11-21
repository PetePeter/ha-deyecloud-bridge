import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.event import async_track_time_change

from .api import DeyeCloudClient, DeyeApiError, normalize_time
from .const import (
    DOMAIN, ATTR_CONFIG_ENTRY_ID,
    CONF_APP_ID, CONF_APP_SECRET, CONF_EMAIL, CONF_PASSWORD,
    CONF_SERVER, CONF_DEVICE_SN, CONF_PROFILE, CONF_RATED_POWER,
    DEFAULT_RATED_POWER, DEFAULT_SERVER,
    DEFAULT_REFRESH_INTERVAL, SERVICE_SET_TOU_SCHEDULE,
)
from .coordinator import DeyeCoordinator
from .profiles import DEFAULT_PROFILE, detect_profile, get_profile

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["binary_sensor", "sensor", "select", "number", "time", "switch", "button"]

# Minutes (clock-aligned) at which telemetry is polled — every 5 min on the hour.
_POLL_MINUTES = list(range(0, 60, DEFAULT_REFRESH_INTERVAL // 60))


def _time(value) -> str:
    try:
        return normalize_time(value)
    except DeyeApiError as e:
        raise vol.Invalid(str(e)) from e


SLOT_SCHEMA = vol.Schema({
    vol.Required("time"): _time,
    vol.Optional("grid_charge", default=False): cv.boolean,
    vol.Optional("generator", default=False): cv.boolean,
    vol.Required("soc"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
    vol.Optional("power"): vol.All(vol.Coerce(int), vol.Range(min=0)),
})
SET_TOU_SCHEMA = vol.Schema({
    vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
    vol.Required("slots"): vol.All(cv.ensure_list, [SLOT_SCHEMA], vol.Length(min=1, max=6)),
})


def _client(hass: HomeAssistant, data: dict, profile=DEFAULT_PROFILE) -> DeyeCloudClient:
    return DeyeCloudClient(
        app_id=data[CONF_APP_ID],
        app_secret=data[CONF_APP_SECRET],
        email=data[CONF_EMAIL],
        password=data[CONF_PASSWORD],
        device_sn=data.get(CONF_DEVICE_SN, ""),
        rated_power=data.get(CONF_RATED_POWER, DEFAULT_RATED_POWER),
        server=data.get(CONF_SERVER, DEFAULT_SERVER),
        profile=profile,
        executor=hass.async_add_executor_job,
    )


async def async_detect_profile(hass: HomeAssistant, data: dict) -> str | None:
    """Profile id from one live telemetry read; None if the inverter can't be read."""
    try:
        raw = await hass.async_add_executor_job(_client(hass, data).read_raw)
    except DeyeApiError as e:
        _LOGGER.warning("Could not detect the inverter model: %s", e)
        return None
    return detect_profile(raw).id


async def _async_pin_profile(hass: HomeAssistant, entry: ConfigEntry, version: int) -> None:
    """Store the detected profile; only a real detection is persisted."""
    profile_id = await async_detect_profile(hass, dict(entry.data))
    data = {**entry.data, CONF_PROFILE: profile_id} if profile_id else dict(entry.data)
    hass.config_entries.async_update_entry(entry, data=data, version=version)
    if profile_id:
        _LOGGER.info("Deye %s: pinned profile %s", entry.data.get(CONF_DEVICE_SN), profile_id)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.version == 1:
        # v2 pins a model profile, detected from a live read: a single-phase entry keeps
        # the LP1 keys it already used. A failed read leaves it unset (setup retries).
        await _async_pin_profile(hass, entry, version=2)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if not (entry.options.get(CONF_PROFILE) or entry.data.get(CONF_PROFILE)):
        await _async_pin_profile(hass, entry, version=entry.version)
        if not entry.data.get(CONF_PROFILE):
            raise ConfigEntryNotReady("Deye: could not read the inverter to detect its model")
    profile = get_profile(entry.options.get(CONF_PROFILE) or entry.data.get(CONF_PROFILE))
    coordinator = DeyeCoordinator(hass, _client(hass, dict(entry.data), profile))
    await coordinator.async_config_entry_first_refresh()
    # The live register read is a slow command through the logger: never block setup on it.
    coordinator.start_settings_read()

    # Clock-aligned telemetry poll: fires on :00/:05/:10.../:55.
    async def _poll(_now):
        await coordinator.async_request_refresh()

    entry.async_on_unload(
        async_track_time_change(hass, _poll, minute=_POLL_MINUTES, second=0)
    )
    entry.async_on_unload(entry.add_update_listener(_async_reload))

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if not hass.services.has_service(DOMAIN, SERVICE_SET_TOU_SCHEDULE):
        hass.services.async_register(
            DOMAIN, SERVICE_SET_TOU_SCHEDULE, _make_set_tou_schedule(hass), schema=SET_TOU_SCHEMA
        )
    return True


def _make_set_tou_schedule(hass: HomeAssistant):
    async def _set_tou_schedule(call: ServiceCall) -> None:
        coordinators = hass.data.get(DOMAIN, {})
        entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
        if entry_id:
            coord = coordinators.get(entry_id)
            if coord is None:
                raise HomeAssistantError(f"Deye: no loaded inverter with config entry {entry_id}")
        elif len(coordinators) == 1:
            coord = next(iter(coordinators.values()))
        else:
            raise HomeAssistantError(
                "Deye: several inverters are configured: set config_entry_id to pick one"
            )
        try:
            await coord.client.set_tou_slots(call.data["slots"])
        except DeyeApiError as e:
            raise HomeAssistantError(f"Deye: could not set the schedule: {e}") from e
        finally:
            coord.mark_config_dirty()
        await coord.async_request_refresh()

    return _set_tou_schedule


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id)
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, SERVICE_SET_TOU_SCHEDULE)
        return True
    return False
