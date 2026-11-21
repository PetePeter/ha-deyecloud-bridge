"""Shared base entities: one unique_id scheme, one DeviceInfo, one write path."""
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import DeyeApiError
from .const import DOMAIN
from .coordinator import DeyeCoordinator
from .profiles import Profile

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class DeyeDescriptionMixin:
    """Fields shared by every Deye entity description."""

    restore: bool = False  # write-only setting: seed from the last HA state at startup
    # Value from the coordinator data; default data[key].
    value_fn: Callable[[dict, Profile], Any] | None = None
    attrs_fn: Callable[[dict], dict] | None = None


class DeyeEntity(CoordinatorEntity[DeyeCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: DeyeCoordinator, description: EntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        sn = coordinator.client.device_sn
        self._attr_unique_id = f"{sn}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, sn)},
            name="Deye Inverter",
            manufacturer="Deye",
            model=coordinator.profile.label,
            serial_number=sn,
        )

    @property
    def _data(self) -> dict:
        return self.coordinator.data or {}

    @property
    def _value(self) -> Any:
        fn = getattr(self.entity_description, "value_fn", None)
        if fn:
            return fn(self._data, self.coordinator.profile)
        return self._data.get(self.entity_description.key)

    @property
    def extra_state_attributes(self) -> dict | None:
        fn = getattr(self.entity_description, "attrs_fn", None)
        return fn(self._data) if fn else None


class DeyeSettingEntity(DeyeEntity, RestoreEntity):
    """Entity for one writable setting of the registry (settings.SETTINGS[key])."""

    def _from_state(self, state: str) -> Any:
        """Restored HA state -> data value; None if it cannot be parsed."""
        return None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        data = self.coordinator.data
        key = self.entity_description.key
        if self.entity_description.restore and data is not None and data.get(key) is None:
            last = await self.async_get_last_state()
            if last is not None and (value := self._from_state(last.state)) is not None:
                data[key] = value

    async def _async_write(self, value: Any) -> None:
        try:
            await self.coordinator.async_write_setting(self.entity_description.key, value)
        except DeyeApiError as e:
            _LOGGER.error("Failed to set %s: %s", self.entity_description.key, e)
            raise HomeAssistantError(f"Deye: could not set {self.name}: {e}") from e
