"""Explicit actions for configured Gree climate entities."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import (
    DATA_QUERY_TARGETS,
    DOMAIN,
    MAX_PROPERTY_NAME_LENGTH,
    MAX_QUERY_PROPERTIES,
)
from .exceptions import GreeCommunicationError, GreeError

SERVICE_QUERY_PROPERTIES = "get_prop_values"
SERVICE_SET_UNIT = "set_controller_temperature_unit"
CONTROLLER_UNITS = {"Celsius": 0, "Fahrenheit": 1}

UNIT_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("unit"): vol.In(CONTROLLER_UNITS),
    }
)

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
    """Resolve action targets against the currently loaded climate entities."""

    def get_target(call: ServiceCall):
        entity_id = call.data["entity_id"]
        target = hass.data.get(DOMAIN, {}).get(DATA_QUERY_TARGETS, {}).get(entity_id)
        if target is None:
            raise ServiceValidationError("Select a loaded Gree ducted climate entity")
        return target

    async def async_get_prop_values(call: ServiceCall) -> ServiceResponse:
        coordinator, zone_id = get_target(call)
        try:
            return await coordinator.async_query_properties(
                zone_id, call.data["prop_list"]
            )
        except (GreeError, ValueError) as err:
            # Keep addresses, session keys and packet contents out of API errors.
            raise ServiceValidationError(
                "Invalid Gree diagnostic property request"
            ) from err

    async def async_set_controller_temperature_unit(call: ServiceCall) -> None:
        coordinator, zone_id = get_target(call)
        try:
            await coordinator.async_set_controller_unit(
                zone_id, CONTROLLER_UNITS[call.data["unit"]]
            )
        except GreeCommunicationError:
            raise HomeAssistantError("Unable to reach the Gree controller") from None
        except GreeError as err:
            raise HomeAssistantError(f"Unable to update controller unit: {err}") from err

    hass.services.async_register(
        DOMAIN,
        SERVICE_QUERY_PROPERTIES,
        async_get_prop_values,
        schema=QUERY_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SET_UNIT, async_set_controller_temperature_unit, schema=UNIT_SCHEMA
    )
