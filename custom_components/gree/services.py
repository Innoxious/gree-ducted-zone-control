"""Manual, read-only diagnostic action for configured Gree climate entities."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import (
    DATA_QUERY_TARGETS,
    DOMAIN,
    MAX_PROPERTY_NAME_LENGTH,
    MAX_QUERY_PROPERTIES,
)
from .exceptions import GreeError

SERVICE_QUERY_PROPERTIES = "get_prop_values"

QUERY_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("prop_list"): vol.All(
            [
                vol.All(
                    str,
                    vol.Length(min=1, max=MAX_PROPERTY_NAME_LENGTH),
                    vol.Match(r"^[A-Za-z][A-Za-z0-9_]*\Z"),
                )
            ],
            vol.Length(min=1, max=MAX_QUERY_PROPERTIES),
        ),
    }
)


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the action once; only currently loaded entities may be queried."""

    async def async_get_prop_values(call: ServiceCall) -> ServiceResponse:
        entity_id = call.data["entity_id"]
        target = hass.data.get(DOMAIN, {}).get(DATA_QUERY_TARGETS, {}).get(entity_id)
        if target is None:
            raise ServiceValidationError("Select a loaded Gree ducted climate entity")
        coordinator, zone_id = target
        try:
            return await coordinator.async_query_properties(
                zone_id, call.data["prop_list"]
            )
        except (GreeError, ValueError) as err:
            # Keep addresses, session keys and packet contents out of API errors.
            raise ServiceValidationError(
                "Invalid Gree diagnostic property request"
            ) from err

    hass.services.async_register(
        DOMAIN,
        SERVICE_QUERY_PROPERTIES,
        async_get_prop_values,
        schema=QUERY_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
