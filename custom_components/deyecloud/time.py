from dataclasses import dataclass
from datetime import time as dt_time

from homeassistant.components.time import TimeEntity, TimeEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import DeyeDescriptionMixin, DeyeSettingEntity


@dataclass(frozen=True, kw_only=True)
class DeyeTimeEntityDescription(TimeEntityDescription, DeyeDescriptionMixin):
    pass


TIMES: tuple[DeyeTimeEntityDescription, ...] = (
    DeyeTimeEntityDescription(key="charge_start", name="Grid Charge Start", icon="mdi:battery-charging"),
    DeyeTimeEntityDescription(key="charge_end", name="Grid Charge End",
                              icon="mdi:battery-charging-outline"),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(DeyeChargeWindowTime(coordinator, desc) for desc in TIMES)


class DeyeChargeWindowTime(DeyeSettingEntity, TimeEntity):
    """Edits only its own slot of the cached TOU schedule (settings.py)."""

    @property
    def native_value(self) -> dt_time | None:
        val = self._value
        try:
            return dt_time(int(val[:2]), int(val[3:5]))
        except (TypeError, ValueError, IndexError):
            return None

    async def async_set_value(self, value: dt_time) -> None:
        await self._async_write(f"{value.hour:02d}:{value.minute:02d}")
