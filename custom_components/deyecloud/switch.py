from dataclasses import dataclass

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import DeyeDescriptionMixin, DeyeSettingEntity
from .settings import time_of_use_key


@dataclass(frozen=True, kw_only=True)
class DeyeSwitchEntityDescription(SwitchEntityDescription, DeyeDescriptionMixin):
    pass


SWITCHES: tuple[DeyeSwitchEntityDescription, ...] = (
    # Allow exporting solar surplus to the grid (still capped by Max Sell Power).
    DeyeSwitchEntityDescription(key="solar_sell", name="Solar Sell", icon="mdi:solar-power"),
    # The inverter's time-of-use schedule; the 6 slots are in the attributes.
    DeyeSwitchEntityDescription(
        key="time_of_use", name="Time of Use", icon="mdi:clock-time-four-outline",
        value_fn=lambda d, profile: d.get(time_of_use_key(profile)),
        attrs_fn=lambda d: {"slots": d["tou_slots"]} if d.get("tou_slots") else {},
    ),
    # Cap grid import at Grid Peak Shaving Power; PV and battery cover the rest.
    # Write-only in the cloud API, so the state is the last one written.
    DeyeSwitchEntityDescription(key="peak_shaving", name="Grid Peak Shaving",
                                icon="mdi:chart-bell-curve-cumulative", restore=True),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(DeyeSwitch(coordinator, desc) for desc in SWITCHES)


class DeyeSwitch(DeyeSettingEntity, SwitchEntity):
    entity_description: DeyeSwitchEntityDescription

    @property
    def is_on(self) -> bool | None:
        return None if self._value is None else bool(self._value)

    def _from_state(self, state: str):
        return {"on": True, "off": False}.get(state)

    async def async_turn_on(self, **kwargs) -> None:
        await self._async_write(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._async_write(False)
