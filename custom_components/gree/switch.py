"""Controller-wide Gree Save switch."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import GreeDuctedCoordinator
from .exceptions import GreeCommunicationError, GreeError


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[GreeDuctedCoordinator],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Publish one Save switch on the master device."""
    async_add_entities([GreeEnergySavingSwitch(entry)])


class GreeEnergySavingSwitch(CoordinatorEntity[GreeDuctedCoordinator], SwitchEntity):
    """Toggle native energy saving independently of the two limits."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_has_entity_name = True
    _attr_translation_key = "energy_saving"

    def __init__(self, entry: ConfigEntry[GreeDuctedCoordinator]) -> None:
        super().__init__(entry.runtime_data)
        self._attr_unique_id = f"{self.coordinator.client.mac}_energy_saving"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    @property
    def available(self) -> bool:
        return self.coordinator.energy_settings is not None

    @property
    def is_on(self) -> bool | None:
        settings = self.coordinator.energy_settings
        return settings.enabled if settings else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set_enabled(False)

    async def _async_set_enabled(self, enabled: bool) -> None:
        try:
            await self.coordinator.async_set_energy_saving(enabled)
        except GreeCommunicationError:
            raise HomeAssistantError("Unable to reach the Gree controller") from None
        except GreeError as err:
            raise HomeAssistantError(str(err)) from err
