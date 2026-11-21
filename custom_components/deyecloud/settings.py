"""Writable settings registry: one entry per setting = how it is read, written, bounded.

Adding a setting: one Setting here plus one entity description on its platform.
Values read from the live registers are decoded by the profile (profiles.py).
"""
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .api import TOU_DEFAULTS, DeyeApiError, DeyeCloudClient, edit_schedule, normalize_time, _int
from .profiles import Profile

SYSTEM = "/config/system"
BATTERY = "/config/battery"

# write(client, value, data) -> extra optimistic updates (besides {key: value}) or None.
# `data` is the coordinator's current data (cached schedule, peak-shaving state...).
Writer = Callable[[DeyeCloudClient, Any, dict], Awaitable[dict | None]]


@dataclass(frozen=True)
class Setting:
    key: str
    write: Writer
    # Cloud read: (endpoint, field) of a /config/* answer; None if not readable there.
    source: tuple[str, str] | None = None
    decode: Callable[[Any], Any] = _int
    min_value: float = 0
    # Upper bound: a number, or a function of (profile, rated power).
    max_value: float | Callable[[Profile, int], float] | None = None

    def max_for(self, profile: Profile, rated_power: int) -> float | None:
        return self.max_value(profile, rated_power) if callable(self.max_value) else self.max_value


def _str(v):
    return None if v is None else str(v)


def _power(power_type: str) -> Writer:
    async def write(client, value, data):
        await client.set_power(power_type, int(value))
    return write


def _battery_param(param_type: str) -> Writer:
    async def write(client, value, data):
        await client.set_battery_param(param_type, int(value))
    return write


async def _work_mode(client, value, data):
    await client.set_work_mode(value)


async def _energy_pattern(client, value, data):
    await client.set_energy_pattern(value)


async def _grid_charge(client, value, data):
    await client.set_battery_mode("GRID_CHARGE", bool(value))


async def _solar_sell(client, value, data):
    await client.set_solar_sell(bool(value))


async def _time_of_use(client, value, data):
    await client.set_time_of_use(bool(value))
    # Profiles without a register map read the state from the TOU config (tou_enabled).
    return {"tou_enabled": bool(value)}


async def _peak_shaving(client, value, data):
    await client.set_grid_peak_shaving(bool(value), data.get("peak_shaving_power"))


async def _peak_shaving_power(client, value, data):
    on = data.get("peak_shaving")
    if on is None:
        # Write-only in the cloud: sending "off" by default could turn it off for real.
        raise DeyeApiError("Grid Peak Shaving state is unknown: switch it on or off first")
    await client.set_grid_peak_shaving(bool(on), int(value))


def _tou(key: str) -> Writer:
    async def write(client, value, data):
        # Normalise first, so the optimistic value is what the inverter will hold.
        value = int(value) if key.endswith("_soc") else normalize_time(value)
        cached = data.get("tou_slots")
        slots = edit_schedule(cached, key, value) if cached else None
        if slots is None:  # nothing to edit in place: write the simple 3-window schedule
            window = {k: d if data.get(k) is None else data[k] for k, d in TOU_DEFAULTS.items()}
            window[key] = value
            await client.set_tou(window["charge_start"], window["charge_end"],
                                 int(window["charge_soc"]), int(window["discharge_soc"]))
            return {key: value}
        await client.set_tou_slots(slots)
        return {key: value, "tou_slots": slots}
    return write


def _battery_current(profile: Profile, rated: int) -> float:
    return profile.battery_current_max


SETTINGS: dict[str, Setting] = {s.key: s for s in (
    Setting("work_mode", _work_mode, (SYSTEM, "systemWorkMode"), _str),
    Setting("energy_pattern", _energy_pattern, (SYSTEM, "energyPattern"), _str),
    Setting("max_sell_power", _power("MAX_SELL_POWER"), (SYSTEM, "maxSellPower"),
            max_value=lambda p, rated: rated),
    Setting("max_solar_power", _power("MAX_SOLAR_POWER"), (SYSTEM, "maxSolarPower"),
            max_value=lambda p, rated: 2 * rated),
    Setting("zero_export_power", _power("ZERO_EXPORT_POWER"), (SYSTEM, "zeroExportPower"),
            max_value=1000),
    Setting("max_charge_current", _battery_param("MAX_CHARGE_CURRENT"),
            (BATTERY, "maxChargeCurrent"), max_value=_battery_current),
    Setting("max_discharge_current", _battery_param("MAX_DISCHARGE_CURRENT"),
            (BATTERY, "maxDischargeCurrent"), max_value=_battery_current),
    Setting("grid_charge_current", _battery_param("GRID_CHARGE_AMPERE"),
            max_value=_battery_current),
    Setting("battery_low_soc", _battery_param("BATT_LOW"), (BATTERY, "battLowCapacity"),
            min_value=5, max_value=50),
    Setting("grid_charge", _grid_charge),
    Setting("solar_sell", _solar_sell),
    Setting("time_of_use", _time_of_use),
    Setting("peak_shaving", _peak_shaving),
    Setting("peak_shaving_power", _peak_shaving_power, max_value=15000),
    Setting("charge_start", _tou("charge_start")),
    Setting("charge_end", _tou("charge_end")),
    Setting("charge_soc", _tou("charge_soc"), min_value=10, max_value=100),
    Setting("discharge_soc", _tou("discharge_soc"), min_value=5, max_value=50),
)}

# Read-only config values, by /config/* endpoint.
_READ_ONLY = {
    BATTERY: {"battery_capacity_ah": "battCapacity", "battery_shutdown_soc": "battShutDownCapacity"},
}

def time_of_use_key(profile: Profile) -> str:
    """Single source of the TOU on/off state: the live register where the profile has
    one, else the cloud TOU config."""
    return "time_of_use" if any(k == "time_of_use" for k, _ in profile.registers.values()) else "tou_enabled"


# Every config key the coordinator carries between config reads.
CONFIG_KEYS = frozenset(SETTINGS) | frozenset(
    k for fields in _READ_ONLY.values() for k in fields
) | {"tou_enabled", "tou_slots", "active_alerts", "recent_alerts"}


def decode_config(path: str, resp: dict) -> dict:
    """Values of one /config/* answer, keyed like the coordinator data."""
    out = {key: resp.get(field) for key, field in _READ_ONLY.get(path, {}).items()}
    for s in SETTINGS.values():
        if s.source and s.source[0] == path:
            out[s.key] = s.decode(resp.get(s.source[1]))
    return out
