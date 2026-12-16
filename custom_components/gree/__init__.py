"""Gree ducted zone control integration."""

from homeassistant.config import config_per_platform
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_MAC, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers.typing import ConfigType

from .configuration import controller_mac, make_client, zone_config
from .const import CONF_DUCTED, CONF_MASTER, DATA_YAML_CONTROLLERS, DOMAIN
from .coordinator import GreeDuctedCoordinator
from .services import async_setup_services

PLATFORMS = [
    Platform.CLIMATE, Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SWITCH, Platform.NUMBER
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register actions and record which controllers still belong to YAML."""
    controllers = {}
    for platform, zone in config_per_platform(config, Platform.CLIMATE):
        mac = zone.get(CONF_MAC) if platform == DOMAIN else None
        if isinstance(mac, str):
            controllers.setdefault(controller_mac(mac), []).append(zone)

    hass.data.setdefault(DOMAIN, {})[DATA_YAML_CONTROLLERS] = controllers
    async_setup_services(hass)
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry[GreeDuctedCoordinator]
) -> bool:
    """Start a single poller for a controller and its room subentries."""
    if not entry.data.get(CONF_DUCTED):
        raise ConfigEntryError(
            translation_domain=DOMAIN, translation_key="other_gree_entry"
        )
    if entry.unique_id in hass.data[DOMAIN][DATA_YAML_CONTROLLERS]:
        raise ConfigEntryError(translation_domain=DOMAIN, translation_key="yaml_active")

    coordinator = GreeDuctedCoordinator(hass, make_client(entry.data))
    coordinator.register_zone(zone_config(entry.data[CONF_MASTER]))
    for subentry in entry.subentries.values():
        coordinator.register_zone(zone_config(subentry.data))
    entry.runtime_data = coordinator
    entry.async_on_unload(coordinator.async_stop)
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.start()
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: ConfigEntry[GreeDuctedCoordinator]
) -> bool:
    """Unload entities and their diagnostic targets before stopping the poller."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)



async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply room changes to the running controller."""
    await hass.config_entries.async_reload(entry.entry_id)
