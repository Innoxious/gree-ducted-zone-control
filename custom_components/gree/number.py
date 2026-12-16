"""Controller-wide Gree Save limits."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MAX_TARGET_C, MIN_TARGET_C
from .coordinator import GreeDuctedCoordinator
from .energy import COOL_MIN, HEAT_MAX
from .exceptions import GreeCommunicationError, GreeError


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[GreeDuctedCoordinator],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Publish independent heat and cool/dry limits on the master device."""
    async_add_entities([GreeEnergyLimit(entry, field) for field in (HEAT_MAX, COOL_MIN)])


class GreeEnergyLimit(CoordinatorEntity[GreeDuctedCoordinator], NumberEntity):
    """A stored native limit, independent of Home Assistant room preferences."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_has_entity_name = True
    # A temperature device class converts the picker into whole °F on some
    # dashboards. Those steps cannot round-trip the controller's whole °C.
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_min_value = MIN_TARGET_C
    _attr_native_max_value = MAX_TARGET_C
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    def __init__(self, entry: ConfigEntry[GreeDuctedCoordinator], field: str) -> None:
        super().__init__(entry.runtime_data)
        self._field = field
        self._attr_translation_key = (
            "energy_saving_heat_max" if field == HEAT_MAX else "energy_saving_cool_min"
        )
        self._attr_unique_id = f"{self.coordinator.client.mac}_{self._attr_translation_key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    @property
    def available(self) -> bool:
        return self.coordinator.energy_settings is not None

    @property
    def native_value(self) -> float | None:
        settings = self.coordinator.energy_settings
        if settings is None:
            return None
        return settings.heat_max if self._field == HEAT_MAX else settings.cool_min

    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.coordinator.async_set_energy_limit(self._field, value)
        except GreeCommunicationError:
            raise HomeAssistantError("Unable to reach the Gree controller") from None
        except GreeError as err:
            raise HomeAssistantError(str(err)) from err
