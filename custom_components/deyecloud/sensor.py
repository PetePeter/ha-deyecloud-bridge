from dataclasses import dataclass, replace
from datetime import date

from homeassistant.components.sensor import (
    SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .entity import DeyeDescriptionMixin, DeyeEntity
from .profiles import TEXT_TELEMETRY

P, E, V, A, T, F = (SensorDeviceClass.POWER, SensorDeviceClass.ENERGY, SensorDeviceClass.VOLTAGE,
                    SensorDeviceClass.CURRENT, SensorDeviceClass.TEMPERATURE, SensorDeviceClass.FREQUENCY)
M, TI = SensorStateClass.MEASUREMENT, SensorStateClass.TOTAL_INCREASING
DIAG = EntityCategory.DIAGNOSTIC


@dataclass(frozen=True, kw_only=True)
class DeyeSensorEntityDescription(SensorEntityDescription, DeyeDescriptionMixin):
    # True: a telemetry value, created only if the profile maps it (or it is text telemetry).
    telemetry: bool = True
    single_phase_name: str | None = None  # name on 1-phase profiles, if different


def _s(key, name, unit, device_class, state_class, icon=None, precision=None, category=None, **kw):
    return DeyeSensorEntityDescription(
        key=key, name=name, native_unit_of_measurement=unit, device_class=device_class,
        state_class=state_class, icon=icon, suggested_display_precision=precision,
        entity_category=category, **kw,
    )


SENSORS: tuple[DeyeSensorEntityDescription, ...] = (
    # Power flow
    _s("solar_power",       "Solar Power",        "W", P, M, "mdi:solar-power",           0),
    _s("pv1_power",         "PV1 Power",          "W", P, M, "mdi:solar-panel",           0),
    _s("pv2_power",         "PV2 Power",          "W", P, M, "mdi:solar-panel",           0),
    _s("house_load",        "House Load",         "W", P, M, "mdi:home-lightning-bolt",   0),
    _s("grid_power",        "Grid Power",         "W", P, M, "mdi:transmission-tower",    0),
    _s("battery_power",     "Battery Power",      "W", P, M, "mdi:battery-charging",      0),
    _s("ups_power",         "UPS Power",          "W", P, M, "mdi:power-plug",            0),
    _s("inverter_power_l1", "Inverter Output L1", "W", P, M, "mdi:lightning-bolt",        0,
       single_phase_name="Inverter Output Power"),
    _s("inverter_power_l2", "Inverter Output L2", "W", P, M, "mdi:lightning-bolt",        0),
    _s("inverter_power_l3", "Inverter Output L3", "W", P, M, "mdi:lightning-bolt",        0),
    # Battery
    _s("battery_soc",       "Battery SOC",        "%", SensorDeviceClass.BATTERY, M, None, 1),
    _s("battery_voltage",   "Battery Voltage",    "V", V, M, None,                        2),
    _s("battery_current",   "Battery Current",    "A", A, M, "mdi:current-dc",            1),
    _s("battery_temp",      "Battery Temperature", "°C", T, M, None,                      1),
    # Energy
    _s("daily_solar",             "Solar Today",             "kWh", E, TI, "mdi:solar-power",               2),
    _s("daily_consumption",       "Consumption Today",       "kWh", E, TI, "mdi:home-lightning-bolt",       2),
    _s("daily_grid_export",       "Grid Export Today",       "kWh", E, TI, "mdi:transmission-tower-export", 2),
    _s("daily_battery_charge",    "Battery Charge Today",    "kWh", E, TI, "mdi:battery-arrow-up",          2),
    _s("daily_battery_discharge", "Battery Discharge Today", "kWh", E, TI, "mdi:battery-arrow-down",        2),
    _s("total_solar",             "Solar Total",             "kWh", E, TI, None,                            2),
    _s("total_consumption",       "Consumption Total",       "kWh", E, TI, "mdi:home-lightning-bolt",       2),
    _s("total_grid_import",       "Grid Import Total",       "kWh", E, TI, "mdi:transmission-tower-import", 2),
    _s("total_grid_export",       "Grid Export Total",       "kWh", E, TI, "mdi:transmission-tower-export", 2),
    _s("total_battery_charge",    "Battery Charge Total",    "kWh", E, TI, None,                            2),
    _s("total_battery_discharge", "Battery Discharge Total", "kWh", E, TI, None,                            2),
    # Grid and inverter electrical detail
    _s("grid_voltage_l1",     "Grid Voltage L1",         "V",   V, M, "mdi:sine-wave",  1,
       single_phase_name="Grid Voltage"),
    _s("grid_voltage_l2",     "Grid Voltage L2",         "V",   V, M, "mdi:sine-wave",  1),
    _s("grid_voltage_l3",     "Grid Voltage L3",         "V",   V, M, "mdi:sine-wave",  1),
    _s("grid_frequency",      "Grid Frequency",          "Hz",  F, M, "mdi:sine-wave",  2),
    _s("grid_current",        "Grid Current",            "A",   A, M, "mdi:current-ac", 2, DIAG),
    _s("grid_reactive_power", "Grid Reactive Power",     "var", SensorDeviceClass.REACTIVE_POWER, M, None, 0, DIAG),
    _s("load_voltage",        "Load Voltage",            "V",   V, M, "mdi:sine-wave",  1, DIAG),
    _s("inverter_voltage",    "Inverter Output Voltage", "V",   V, M, "mdi:sine-wave",  1, DIAG),
    _s("inverter_current",    "Inverter Output Current", "A",   A, M, "mdi:current-ac", 2, DIAG),
    _s("inverter_frequency",  "Inverter Output Frequency", "Hz", F, M, "mdi:sine-wave", 2, DIAG),
    _s("power_factor",        "Power Factor",            None,  SensorDeviceClass.POWER_FACTOR, M, None, 2, DIAG),
    _s("pv1_voltage",         "PV1 Voltage",             "V",   V, M, "mdi:solar-panel", 1, DIAG),
    _s("pv2_voltage",         "PV2 Voltage",             "V",   V, M, "mdi:solar-panel", 1, DIAG),
    _s("pv1_current",         "PV1 Current",             "A",   A, M, "mdi:solar-panel", 2, DIAG),
    _s("pv2_current",         "PV2 Current",             "A",   A, M, "mdi:solar-panel", 2, DIAG),
    _s("inverter_temp",       "Inverter Temperature",    "°C",  T, M, None,              1),
    _s("dc_temp",             "DC Temperature",          "°C",  T, M, None,              1, DIAG),
    _s("rated_power",         "Rated Power",             "W",   P, None, "mdi:flash",    0, DIAG),
    # BMS
    _s("bms_voltage",                 "BMS Voltage",                 "V", V, M, None,             2, DIAG),
    _s("bms_current",                 "BMS Current",                 "A", A, M, "mdi:current-dc", 1, DIAG),
    _s("bms_temperature",             "BMS Temperature",             "°C", T, M, None,            1, DIAG),
    _s("bms_soc",                     "BMS SOC",                     "%", SensorDeviceClass.BATTERY, M, None, 0, DIAG),
    _s("bms_charge_voltage",          "BMS Charge Voltage",          "V", V, M, None,             2, DIAG),
    _s("bms_charge_current_limit",    "BMS Charge Current Limit",    "A", A, M, "mdi:current-dc", 0, DIAG),
    _s("bms_discharge_current_limit", "BMS Discharge Current Limit", "A", A, M, "mdi:current-dc", 0, DIAG),
    # Text telemetry
    _s("grid_relay_status", "Grid Relay",      None, None, None, "mdi:electric-switch", category=DIAG),
    _s("firmware_main",     "Firmware (Main)", None, None, None, "mdi:chip", category=DIAG),
    _s("firmware_hmi",      "Firmware (HMI)",  None, None, None, "mdi:chip", category=DIAG),
    # Configuration read back (writable ones are number/select/switch entities)
    _s("max_sell_power",       "Max Sell Power",       "W",  P, M, "mdi:transmission-tower-export", 0,
       telemetry=False),
    _s("battery_capacity_ah",  "Battery Capacity",     "Ah", None, None, "mdi:battery-high",        0, DIAG,
       telemetry=False),
    _s("battery_shutdown_soc", "Battery Shutdown SOC", "%",  None, None, "mdi:battery-off-outline", 0, DIAG,
       telemetry=False),
    _s("active_alerts", "Active Alerts", None, None, M, "mdi:alert-circle-outline", telemetry=False,
       attrs_fn=lambda data: {"recent": data.get("recent_alerts") or []}),
)

DAILY_GRID_IMPORT = _s("daily_grid_import", "Grid Import Today", "kWh", E, TI,
                       "mdi:transmission-tower-import", 2)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    profile = coordinator.profile
    entities: list[SensorEntity] = []
    for desc in SENSORS:
        if desc.telemetry and desc.key not in profile.telemetry and desc.key not in TEXT_TELEMETRY:
            continue
        if profile.phases == 1 and desc.single_phase_name:
            desc = replace(desc, name=desc.single_phase_name)
        entities.append(DeyeSensor(coordinator, desc))
    # Models without a daily import key get it derived from the lifetime total.
    if "daily_grid_import" in profile.telemetry:
        entities.append(DeyeSensor(coordinator, DAILY_GRID_IMPORT))
    else:
        entities.append(DeyeDailyGridImportSensor(coordinator, DAILY_GRID_IMPORT))
    async_add_entities(entities)


class DeyeSensor(DeyeEntity, SensorEntity):
    entity_description: DeyeSensorEntityDescription

    @property
    def native_value(self):
        return self._value


@dataclass
class _DailyExtraData(ExtraStoredData):
    """Persisted baseline so the daily total survives restarts."""

    baseline: float | None
    day: str | None

    def as_dict(self) -> dict:
        return {"baseline": self.baseline, "day": self.day}


class DeyeDailyGridImportSensor(DeyeEntity, RestoreEntity, SensorEntity):
    """Grid energy imported today, derived from the cumulative total.

    For models whose telemetry has no daily import value: record the total at the
    start of each local day and report the difference. The baseline is persisted,
    so a restart mid-day keeps the running total.
    """

    def __init__(self, coordinator, description) -> None:
        super().__init__(coordinator, description)
        self._baseline: float | None = None
        self._day: date | None = None
        self._value: float | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        extra = await self.async_get_last_extra_data()
        if extra is not None:
            data = extra.as_dict()
            self._baseline = data.get("baseline")
            stored_day = data.get("day")
            self._day = date.fromisoformat(stored_day) if stored_day else None
        self._recalculate()

    @property
    def extra_restore_state_data(self) -> _DailyExtraData:
        return _DailyExtraData(self._baseline, self._day.isoformat() if self._day else None)

    @property
    def native_value(self):
        return self._value

    @callback
    def _handle_coordinator_update(self) -> None:
        self._recalculate()
        super()._handle_coordinator_update()

    def _recalculate(self) -> None:
        total = self._data.get("total_grid_import")
        if total is None:
            return
        today = dt_util.now().date()
        # New day, first run, or the meter counter went backwards → rebaseline.
        if self._day != today or self._baseline is None or total < self._baseline:
            self._baseline = total
            self._day = today
        self._value = round(total - self._baseline, 2)
