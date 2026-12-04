"""Diagnostics: raw Deye Cloud read responses for this inverter (personal data redacted).

Only plain reads: the live register read is a command through the logger, so its last
cached answer is shown instead of sending a new one.
"""
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .api import DeyeApiError
from .const import (
    DOMAIN, CONF_APP_ID, CONF_APP_SECRET, CONF_DEVICE_SN, CONF_EMAIL, CONF_PASSWORD,
    CONF_STATION_ID,
)

REDACTED = "**REDACTED**"
# Matched case-insensitively, at any depth; also as the "key" of {key, value} items
# (the /device/latest dataList reports the serial number that way).
TO_REDACT = {k.lower() for k in (
    CONF_APP_ID, CONF_APP_SECRET, CONF_EMAIL, CONF_PASSWORD, CONF_DEVICE_SN, CONF_STATION_ID,
    "appId", "appSecret", "email", "password", "token", "accessToken",
    "deviceSn", "sn", "serialNumber", "loggerSn", "stationId", "id",
    "lat", "lon", "lng", "latitude", "longitude", "locationLat", "locationLng",
    "address", "locationAddress", "createBy",
)}


def redact(obj):
    if isinstance(obj, dict):
        if str(obj.get("key", "")).lower() in TO_REDACT and "value" in obj:
            return {**obj, "value": REDACTED}
        return {k: REDACTED if str(k).lower() in TO_REDACT else redact(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


def _collect(client, station_id) -> dict:
    sn = client.device_sn

    def safe(path, payload):
        try:
            return client._post(path, payload)
        except DeyeApiError as e:  # diagnostics must never fail as a whole
            return {"error": repr(e)}

    return {
        "device_latest": safe("/device/latest", {"deviceList": [sn]}),
        "measure_points": safe("/device/measurePoints", {"deviceSn": sn}),
        "config_system": safe("/config/system", {"deviceSn": sn}),
        "config_tou": safe("/config/tou", {"deviceSn": sn}),
        "config_battery": safe("/config/battery", {"deviceSn": sn}),
        "station_latest": safe("/station/latest", {"stationId": int(station_id)})
        if station_id else {"error": "no station id"},
    }


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    client = coordinator.client
    raw = await hass.async_add_executor_job(_collect, client, entry.data.get(CONF_STATION_ID))
    raw["dynamic_control_read_cached"] = client.last_settings_order
    return redact({
        "entry_data": dict(entry.data),
        "entry_options": dict(entry.options),
        "profile": client.profile.id,
        "coordinator_data": coordinator.data,
        "api": raw,
    })
