from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import DeyeEntity

REFRESH_SETTINGS = ButtonEntityDescription(
    key="refresh_settings", name="Refresh Settings", icon="mdi:refresh",
    entity_category=EntityCategory.CONFIG,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([DeyeRefreshSettingsButton(coordinator, REFRESH_SETTINGS)])


class DeyeRefreshSettingsButton(DeyeEntity, ButtonEntity):
    """Re-read every inverter setting now instead of waiting for the 15-minute cycle."""

    async def async_press(self) -> None:
        self.coordinator.mark_config_dirty()
        await self.coordinator.async_refresh()
