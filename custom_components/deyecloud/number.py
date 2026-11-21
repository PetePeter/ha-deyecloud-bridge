from dataclasses import dataclass

from homeassistant.components.number import (
    NumberDeviceClass, NumberEntity, NumberEntityDescription, NumberMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import DeyeDescriptionMixin, DeyeSettingEntity
from .settings import SETTINGS

W, AMP = NumberDeviceClass.POWER, NumberDeviceClass.CURRENT


@dataclass(frozen=True, kw_only=True)
class DeyeNumberEntityDescription(NumberEntityDescription, DeyeDescriptionMixin):
    pass


def _n(key, name, icon, unit, device_class=None, step=1, mode=NumberMode.BOX, **kw):
    return DeyeNumberEntityDescription(
        key=key, name=name, icon=icon, native_unit_of_measurement=unit,
        device_class=device_class, native_step=step, mode=mode, **kw,
    )


# Bounds come from the settings registry (settings.py).
NUMBERS: tuple[DeyeNumberEntityDescription, ...] = (
    _n("max_sell_power",    "Max Sell Power",    "mdi:transmission-tower-export", "W", W, 10),
    _n("max_solar_power",   "Max Solar Power",   "mdi:solar-power-variant",       "W", W, 100),
    _n("zero_export_power", "Zero Export Power", "mdi:transmission-tower-off",    "W", W, 10),
    _n("peak_shaving_power", "Grid Peak Shaving Power", "mdi:transmission-tower-import", "W", W, 100,
       restore=True),
    _n("charge_soc",    "Charge Target SOC",   "mdi:battery-arrow-up",   "%", step=5, mode=NumberMode.SLIDER),
    _n("discharge_soc", "Discharge Floor SOC", "mdi:battery-arrow-down", "%", step=5, mode=NumberMode.SLIDER),
    _n("grid_charge_current",   "Grid Charge Current",   "mdi:current-dc",                 "A", AMP),
    _n("max_charge_current",    "Max Charge Current",    "mdi:battery-arrow-up-outline",   "A", AMP),
    _n("max_discharge_current", "Max Discharge Current", "mdi:battery-arrow-down-outline", "A", AMP),
    _n("battery_low_soc",       "Battery Low SOC",       "mdi:battery-low",                "%"),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(DeyeNumber(coordinator, desc) for desc in NUMBERS)


class DeyeNumber(DeyeSettingEntity, NumberEntity):
    entity_description: DeyeNumberEntityDescription

    def __init__(self, coordinator, description) -> None:
        super().__init__(coordinator, description)
        setting = SETTINGS[description.key]
        self._attr_native_min_value = float(setting.min_value)
        self._attr_native_max_value = float(
            setting.max_for(coordinator.profile, coordinator.client.rated_power)
        )

    @property
    def native_value(self) -> float | None:
        try:
            return float(self._value)
        except (TypeError, ValueError):
            return None

    def _from_state(self, state: str):
        try:
            return int(float(state))
        except (TypeError, ValueError):
            return None

    async def async_set_native_value(self, value: float) -> None:
        await self._async_write(int(value))
