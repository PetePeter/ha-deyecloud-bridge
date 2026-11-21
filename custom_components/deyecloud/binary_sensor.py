from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass, BinarySensorEntity, BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import DeyeEntity

_GRID_VOLTAGE_THRESHOLD = 100.0   # V — below this on all phases = grid absent
_GRID_FREQUENCY_MIN     = 45.0    # Hz
_GRID_FREQUENCY_MAX     = 55.0    # Hz

GRID_CONNECTED = BinarySensorEntityDescription(
    key="grid_connected", name="Grid Connected", icon="mdi:transmission-tower",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([DeyeGridConnectedSensor(coordinator, GRID_CONNECTED)])


class DeyeGridConnectedSensor(DeyeEntity, BinarySensorEntity):
    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        if data is None:
            return None
        # The inverter's own grid relay is the direct answer when it reports one.
        relay = data.get("grid_relay_status")
        if relay:
            return relay.lower().replace("-", "").replace(" ", "") in ("pullin", "on", "closed")
        voltage = max(data.get(k) or 0.0 for k in ("grid_voltage_l1", "grid_voltage_l2", "grid_voltage_l3"))
        freq = data.get("grid_frequency") or 0.0
        return voltage > _GRID_VOLTAGE_THRESHOLD and _GRID_FREQUENCY_MIN <= freq <= _GRID_FREQUENCY_MAX
