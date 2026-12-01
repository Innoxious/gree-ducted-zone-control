"""Gree ducted zone control integration."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers.typing import ConfigType

from .services import async_setup_services


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register read-only actions when the YAML integration is loaded."""
    async_setup_services(hass)
    return True
