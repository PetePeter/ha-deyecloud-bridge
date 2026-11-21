from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, ENERGY_PATTERN_LABELS, WORK_MODE_LABELS
from .entity import DeyeDescriptionMixin, DeyeSettingEntity


@dataclass(frozen=True, kw_only=True)
class DeyeSelectEntityDescription(SelectEntityDescription, DeyeDescriptionMixin):
    labels: dict  # data value -> option label


SELECTS: tuple[DeyeSelectEntityDescription, ...] = (
    DeyeSelectEntityDescription(key="work_mode", name="Work Mode", icon="mdi:solar-power-variant",
                                labels=WORK_MODE_LABELS),
    # Battery First: solar charges the battery before the loads. Load First: the reverse.
    DeyeSelectEntityDescription(key="energy_pattern", name="Energy Pattern", icon="mdi:battery-sync",
                                labels=ENERGY_PATTERN_LABELS),
    # Inverter master Grid Charge switch (app: Battery Setting-3); last value restored.
    DeyeSelectEntityDescription(key="grid_charge", name="Grid Charge",
                                icon="mdi:transmission-tower-import",
                                labels={True: "Enable", False: "Disable"}, restore=True),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(DeyeSelect(coordinator, desc) for desc in SELECTS)


class DeyeSelect(DeyeSettingEntity, SelectEntity):
    entity_description: DeyeSelectEntityDescription

    def __init__(self, coordinator, description) -> None:
        super().__init__(coordinator, description)
        self._attr_options = list(description.labels.values())

    @property
    def current_option(self) -> str | None:
        return self.entity_description.labels.get(self._value)

    def _from_state(self, state: str):
        return next((v for v, label in self.entity_description.labels.items() if label == state), None)

    async def async_select_option(self, option: str) -> None:
        await self._async_write(self._from_state(option))
