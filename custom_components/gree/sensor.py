"""Read-only panel diagnostics for the controller device."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_MASTER, CONF_OPEN_ZONE_ID, CONF_OPEN_ZONE_NAME, CONF_ZONE_ID, DOMAIN
from .coordinator import GreeDuctedCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[GreeDuctedCoordinator],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Attach diagnostics to the master, even without matching rooms."""
    async_add_entities([AlwaysOpenZoneSensor(entry)])


class AlwaysOpenZoneSensor(CoordinatorEntity[GreeDuctedCoordinator], SensorEntity):
    """Show the panel designation independently of manual room protection."""

    _attr_has_entity_name = True
    _attr_translation_key = "always_open_zone"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ConfigEntry[GreeDuctedCoordinator]) -> None:
        super().__init__(entry.runtime_data)
        self._attr_unique_id = f"{entry.unique_id}_always_open_zone"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name=entry.data[CONF_MASTER][CONF_NAME]
        )
        self._names = {
            room.data[CONF_ZONE_ID]: room.data[CONF_NAME] for room in entry.subentries.values()
        }
        if CONF_OPEN_ZONE_NAME in entry.options:
            self._names.setdefault(entry.options[CONF_OPEN_ZONE_ID], entry.options[CONF_OPEN_ZONE_NAME])

    @property
    def native_value(self) -> str | None:
        zone = self.coordinator.open_zone
        if zone is None:
            return None
        name = self.coordinator.open_zone_name or self._names.get(zone)
        return f"Zone {zone} · {name}" if name else f"Zone {zone}"

    @property
    def extra_state_attributes(self) -> dict:
        zone = self.coordinator.open_zone
        if zone is None:
            return {}
        rooms = self.coordinator.discovered_rooms
        attributes = {
            "zone_id": zone,
            "detection_source": "wall_controller",
            "controller_discovered": zone in rooms if rooms is not None else None,
        }
        if name := self.coordinator.open_zone_name or self._names.get(zone):
            attributes["room_name"] = name
        return attributes
