"""Read-only fault indicator for the master controller."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_MASTER, CONF_ZONE_ID, DOMAIN
from .coordinator import GreeDuctedCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[GreeDuctedCoordinator],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register the controller fault indicator."""
    async_add_entities([GreeProblemSensor(entry)])


class GreeProblemSensor(CoordinatorEntity[GreeDuctedCoordinator], BinarySensorEntity):
    """Indicate a general malfunction without decoding individual faults."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_registry_enabled_default = True
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "problem"

    def __init__(self, entry: ConfigEntry[GreeDuctedCoordinator]) -> None:
        super().__init__(entry.runtime_data)
        self._zone_id = entry.data[CONF_MASTER][CONF_ZONE_ID]
        self._attr_unique_id = f"gree_ducted_{self.coordinator.client.mac}_problem"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    @property
    def available(self) -> bool:
        return self.coordinator.zone_available(self._zone_id)

    @property
    def is_on(self) -> bool | None:
        """GREE+ treats any nonzero error value as a malfunction."""
        snapshot = self.coordinator.zone_snapshot(self._zone_id)
        value = snapshot.values.get("AllErr") if snapshot else None
        return bool(value) if type(value) is int and value >= 0 else None
