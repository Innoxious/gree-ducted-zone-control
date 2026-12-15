"""Shared controller and zone configuration for YAML and the setup wizard."""

from collections.abc import Mapping
from typing import Any

from homeassistant.const import CONF_HOST, CONF_MAC, CONF_NAME, CONF_PORT, CONF_TIMEOUT

from .const import (
    CONF_ALWAYS_OPEN,
    CONF_DISABLE_AVAILABLE_CHECK,
    CONF_ENCRYPTION_KEY,
    CONF_ENCRYPTION_VERSION,
    CONF_MASTER,
    CONF_MAX_ONLINE_ATTEMPTS,
    CONF_TARGET_TEMP_STEP,
    CONF_TEMP_SENSOR,
    CONF_UID,
    CONF_ZONE_ID,
    DEFAULT_MAX_ONLINE_ATTEMPTS,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
)
from .coordinator import ZoneConfig
from .protocol import GreeDuctedClient

CONTROLLER_FIELDS = (
    CONF_HOST, CONF_MAC, CONF_PORT, CONF_TIMEOUT, CONF_ENCRYPTION_VERSION,
    CONF_ENCRYPTION_KEY, CONF_UID,
)
ZONE_FIELDS = (
    CONF_NAME, CONF_ZONE_ID, CONF_MASTER, CONF_TEMP_SENSOR, CONF_TARGET_TEMP_STEP,
    CONF_MAX_ONLINE_ATTEMPTS, CONF_DISABLE_AVAILABLE_CHECK, CONF_ALWAYS_OPEN,
)


def controller_mac(value: str) -> str:
    """Keep the MAC normalization used in existing entity unique IDs."""
    return value.replace(":", "").replace("-", "").lower()


def make_client(config: Mapping[str, Any]) -> GreeDuctedClient:
    """Build a protocol client from YAML or a Home Assistant config entry."""
    return GreeDuctedClient(
        config[CONF_HOST],
        config.get(CONF_PORT, DEFAULT_PORT),
        controller_mac(config[CONF_MAC]),
        timeout=config.get(CONF_TIMEOUT, DEFAULT_TIMEOUT),
        encryption_version=config.get(CONF_ENCRYPTION_VERSION, 1),
        encryption_key=config.get(CONF_ENCRYPTION_KEY),
        uid=config.get(CONF_UID, 0),
    )


def zone_config(config: Mapping[str, Any]) -> ZoneConfig:
    """Return the polling configuration for a master or room."""
    return ZoneConfig(
        zone_id=config[CONF_ZONE_ID],
        master=config.get(CONF_MASTER, False),
        max_failures=config.get(CONF_MAX_ONLINE_ATTEMPTS, DEFAULT_MAX_ONLINE_ATTEMPTS),
        always_open=config.get(CONF_ALWAYS_OPEN, False),
    )
