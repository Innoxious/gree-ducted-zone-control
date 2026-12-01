"""Climate entities for the Gree ducted zone controller."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.components.climate import (
    PLATFORM_SCHEMA,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import (
    ATTR_TEMPERATURE,
    ATTR_UNIT_OF_MEASUREMENT,
    CONF_HOST,
    CONF_MAC,
    CONF_NAME,
    CONF_PORT,
    CONF_TIMEOUT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import (
    DATA_COORDINATORS,
    DATA_QUERY_TARGETS,
    DEFAULT_MAX_ONLINE_ATTEMPTS,
    DEFAULT_NAME,
    DEFAULT_PORT,
    DEFAULT_TARGET_TEMP_STEP,
    DEFAULT_TIMEOUT,
    DOMAIN,
    FAN_MODES,
    MAX_TEMP,
    MIN_TEMP,
)
from .coordinator import GreeDuctedCoordinator, ZoneConfig, ZoneSnapshot
from .exceptions import GreeError
from .protocol import GreeDuctedClient

_LOGGER = logging.getLogger(__name__)

CONF_TARGET_TEMP_STEP = "target_temp_step"
CONF_TEMP_SENSOR = "temp_sensor"
CONF_ENCRYPTION_KEY = "encryption_key"
CONF_UID = "uid"
CONF_ENCRYPTION_VERSION = "encryption_version"
CONF_DISABLE_AVAILABLE_CHECK = "disable_available_check"
CONF_MAX_ONLINE_ATTEMPTS = "max_online_attempts"
CONF_ZONE_ID = "zone_id"
CONF_MASTER = "master"

# Retained in the schema so existing YAML does not unexpectedly stop loading.
# The live ducted controller does not expose these conventional Gree fields.
LEGACY_HELPER_OPTIONS = (
    "lights",
    "xfan",
    "health",
    "powersave",
    "sleep",
    "eightdegheat",
    "air",
    "target_temp",
    "auto_xfan",
    "auto_light",
    "anti_direct_blow",
    "light_sensor",
)

PLATFORM_SCHEMA = PLATFORM_SCHEMA.extend(
    {
        vol.Optional(CONF_NAME, default=DEFAULT_NAME): cv.string,
        vol.Required(CONF_HOST): cv.string,
        vol.Optional(CONF_PORT, default=DEFAULT_PORT): cv.port,
        vol.Required(CONF_MAC): cv.string,
        vol.Required(CONF_ZONE_ID): vol.All(vol.Coerce(int), vol.Range(min=0, max=99)),
        vol.Optional(CONF_MASTER, default=False): cv.boolean,
        vol.Optional(CONF_TIMEOUT, default=DEFAULT_TIMEOUT): vol.Coerce(float),
        vol.Optional(
            CONF_TARGET_TEMP_STEP, default=DEFAULT_TARGET_TEMP_STEP
        ): vol.Coerce(float),
        vol.Optional(CONF_TEMP_SENSOR): cv.entity_id,
        vol.Optional(CONF_ENCRYPTION_KEY): cv.string,
        vol.Optional(CONF_UID, default=0): vol.Coerce(int),
        vol.Optional(CONF_ENCRYPTION_VERSION, default=1): vol.In((1, 2)),
        vol.Optional(CONF_DISABLE_AVAILABLE_CHECK, default=False): cv.boolean,
        vol.Optional(
            CONF_MAX_ONLINE_ATTEMPTS, default=DEFAULT_MAX_ONLINE_ATTEMPTS
        ): cv.positive_int,
        **{vol.Optional(option): cv.entity_id for option in LEGACY_HELPER_OPTIONS},
        vol.Optional("horizontal_swing", default=False): cv.boolean,
    }
)


async def async_setup_platform(
    hass: HomeAssistant,
    config: dict[str, Any],
    async_add_entities: AddEntitiesCallback,
    discovery_info: dict[str, Any] | None = None,
) -> None:
    """Set up one YAML-defined ducted zone."""
    host = config[CONF_HOST]
    port = config[CONF_PORT]
    mac = config[CONF_MAC].replace(":", "").replace("-", "").lower()
    encryption_version = config[CONF_ENCRYPTION_VERSION]
    uid = config[CONF_UID]
    controller_key = (host, port, mac, encryption_version, uid)

    domain_data = hass.data.setdefault(DOMAIN, {})
    coordinators: dict[tuple[Any, ...], GreeDuctedCoordinator] = domain_data.setdefault(
        DATA_COORDINATORS, {}
    )
    coordinator = coordinators.get(controller_key)
    if coordinator is None:
        coordinator = GreeDuctedCoordinator(
            hass,
            GreeDuctedClient(
                host,
                port,
                mac,
                timeout=config[CONF_TIMEOUT],
                encryption_version=encryption_version,
                encryption_key=config.get(CONF_ENCRYPTION_KEY),
                uid=uid,
            ),
        )
        coordinators[controller_key] = coordinator
        coordinator.start()

    zone_id = config[CONF_ZONE_ID]
    coordinator.register_zone(
        ZoneConfig(
            zone_id=zone_id,
            master=config[CONF_MASTER],
            max_failures=config[CONF_MAX_ONLINE_ATTEMPTS],
        )
    )

    configured_legacy_options = [
        option for option in LEGACY_HELPER_OPTIONS if config.get(option) is not None
    ]
    if configured_legacy_options:
        _LOGGER.warning(
            "Zone %s configures conventional Gree helpers that the live ducted "
            "protocol does not expose: %s",
            zone_id,
            ", ".join(configured_legacy_options),
        )

    async_add_entities(
        [
            GreeDuctedClimate(
                coordinator=coordinator,
                name=config[CONF_NAME],
                mac=mac,
                zone_id=zone_id,
                master=config[CONF_MASTER],
                target_temperature_step=config[CONF_TARGET_TEMP_STEP],
                temp_sensor_entity_id=config.get(CONF_TEMP_SENSOR),
                disable_available_check=config[CONF_DISABLE_AVAILABLE_CHECK],
            )
        ]
    )


class GreeDuctedClimate(CoordinatorEntity[GreeDuctedCoordinator], ClimateEntity):
    """A master or room-zone climate entity."""

    _attr_should_poll = False
    _attr_temperature_unit = UnitOfTemperature.CELSIUS

    def __init__(
        self,
        *,
        coordinator: GreeDuctedCoordinator,
        name: str,
        mac: str,
        zone_id: int,
        master: bool,
        target_temperature_step: float,
        temp_sensor_entity_id: str | None,
        disable_available_check: bool,
    ) -> None:
        super().__init__(coordinator)
        self._attr_name = name
        self._attr_unique_id = f"climate.gree_{mac}_{zone_id}"
        self._zone_id = zone_id
        self._master = master
        self._attr_target_temperature_step = target_temperature_step
        self._temp_sensor_entity_id = temp_sensor_entity_id
        self._disable_available_check = disable_available_check
        self._external_temperature: float | None = None

        self._attr_hvac_modes = (
            [
                HVACMode.AUTO,
                HVACMode.COOL,
                HVACMode.HEAT,
                HVACMode.DRY,
                HVACMode.FAN_ONLY,
                HVACMode.OFF,
            ]
            if master
            else [HVACMode.OFF, HVACMode.AUTO]
        )
        self._attr_fan_modes = FAN_MODES if master else None

    @property
    def available(self) -> bool:
        """Return per-zone availability unless explicitly disabled."""
        if self._disable_available_check:
            return True
        return self.coordinator.zone_available(self._zone_id)

    @property
    def current_temperature(self) -> float | None:
        """Return an explicitly configured external sensor temperature."""
        return self._external_temperature

    @property
    def target_temperature(self) -> float | None:
        """Return the decoded zone setpoint."""
        if self._master:
            return None
        value = self._value("StTem")
        return float(value) + MIN_TEMP if value is not None else None

    @property
    def min_temp(self) -> float:
        return MIN_TEMP

    @property
    def max_temp(self) -> float:
        return MAX_TEMP

    @property
    def hvac_mode(self) -> HVACMode:
        """Return the current master or zone mode."""
        if self._value("Pow") == 0:
            return HVACMode.OFF
        if not self._master:
            return HVACMode.AUTO
        mode = self._value("Mod")
        if isinstance(mode, int) and 0 <= mode < len(self._attr_hvac_modes):
            return self._attr_hvac_modes[mode]
        return HVACMode.OFF

    @property
    def fan_mode(self) -> str | None:
        """Return the master fan mode."""
        if not self._master:
            return None
        quiet = self._value("Quier")
        if isinstance(quiet, (int, float)) and quiet >= 1:
            return "Quiet"
        speed = self._value("WdSpd")
        if isinstance(speed, int) and 0 <= speed <= 6:
            return FAN_MODES[speed]
        return None

    @property
    def supported_features(self) -> ClimateEntityFeature:
        features = ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        if self._master:
            return features | ClimateEntityFeature.FAN_MODE
        return features | ClimateEntityFeature.TARGET_TEMPERATURE

    async def async_added_to_hass(self) -> None:
        """Subscribe to coordinator and optional external sensor updates."""
        await super().async_added_to_hass()
        targets = self.hass.data[DOMAIN].setdefault(DATA_QUERY_TARGETS, {})
        target = (self.coordinator, self._zone_id)
        targets[self.entity_id] = target

        @callback
        def remove_query_target() -> None:
            if targets.get(self.entity_id) == target:
                targets.pop(self.entity_id)

        self.async_on_remove(remove_query_target)
        if self._temp_sensor_entity_id is not None:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass,
                    [self._temp_sensor_entity_id],
                    self._async_temp_sensor_changed,
                )
            )
            state = self.hass.states.get(self._temp_sensor_entity_id)
            if state is not None:
                self._update_external_temperature(state)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        temperature = kwargs.get(ATTR_TEMPERATURE)
        if temperature is None or self._master or self._value("Pow") == 0:
            return
        temperature = float(temperature)
        if not MIN_TEMP <= temperature <= MAX_TEMP:
            raise HomeAssistantError(
                f"Temperature must be between {MIN_TEMP} and {MAX_TEMP}°C"
            )
        await self._async_command({"StTem": round(temperature - MIN_TEMP)})

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode not in self._attr_hvac_modes:
            raise HomeAssistantError(f"Unsupported HVAC mode: {hvac_mode}")
        if hvac_mode == HVACMode.OFF:
            await self._async_command({"Pow": 0})
            return
        if self._master:
            await self._async_command(
                {"Pow": 1, "Mod": self._attr_hvac_modes.index(hvac_mode)}
            )
        else:
            await self._async_command({"Pow": 1})

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        if not self._master or fan_mode not in FAN_MODES:
            raise HomeAssistantError(f"Unsupported fan mode: {fan_mode}")
        if fan_mode == "Turbo":
            await self._async_command({"WdSpd": 6, "Quier": 0})
        elif fan_mode == "Quiet":
            await self._async_command({"WdSpd": 1, "Quier": 1})
        else:
            await self._async_command(
                {"WdSpd": FAN_MODES.index(fan_mode), "Quier": 0}
            )

    async def async_turn_on(self) -> None:
        await self._async_command({"Pow": 1})

    async def async_turn_off(self) -> None:
        await self._async_command({"Pow": 0})

    async def _async_command(self, changes: dict[str, int | float]) -> None:
        try:
            await self.coordinator.async_set_zone_options(self._zone_id, changes)
        except GreeError as err:
            raise HomeAssistantError(
                f"Unable to update Gree zone {self._zone_id}: {err}"
            ) from err

    @callback
    def _async_temp_sensor_changed(
        self, event: Event[EventStateChangedData]
    ) -> None:
        state = event.data["new_state"]
        if state is None:
            return
        self._update_external_temperature(state)
        self.async_write_ha_state()

    @callback
    def _update_external_temperature(self, state: Any) -> None:
        if state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return
        try:
            value = float(state.state)
            unit = state.attributes.get(
                ATTR_UNIT_OF_MEASUREMENT, UnitOfTemperature.CELSIUS
            )
            self._external_temperature = TemperatureConverter.convert(
                value, unit, UnitOfTemperature.CELSIUS
            )
        except (TypeError, ValueError):
            _LOGGER.warning(
                "External temperature sensor %s has invalid state %r",
                self._temp_sensor_entity_id,
                state.state,
            )

    def _snapshot(self) -> ZoneSnapshot | None:
        return self.coordinator.zone_snapshot(self._zone_id)

    def _value(self, name: str) -> Any:
        snapshot = self._snapshot()
        return snapshot.values.get(name) if snapshot is not None else None
