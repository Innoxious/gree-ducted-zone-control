"""Climate entities for the Gree ducted zone controller."""

from __future__ import annotations

import logging
from collections.abc import Mapping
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
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import (
    CONF_ALWAYS_OPEN,
    CONF_DISABLE_AVAILABLE_CHECK,
    CONF_DUCTED,
    CONF_ENCRYPTION_KEY,
    CONF_ENCRYPTION_VERSION,
    CONF_MASTER,
    CONF_MAX_ONLINE_ATTEMPTS,
    CONF_MAX_TEMP,
    CONF_MIN_TEMP,
    CONF_TARGET_TEMP_STEP,
    CONF_TEMP_SENSOR,
    CONF_UID,
    CONF_ZONE_ID,
    DATA_COORDINATORS,
    DATA_QUERY_TARGETS,
    DATA_YAML_CONTROLLERS,
    DEFAULT_MAX_ONLINE_ATTEMPTS,
    DEFAULT_MAX_TEMP,
    DEFAULT_MIN_TEMP,
    DEFAULT_NAME,
    DEFAULT_PORT,
    DEFAULT_TARGET_TEMP_STEP,
    DEFAULT_TIMEOUT,
    DOMAIN,
    FAN_MODES,
    MASTER_MODE_CODES,
    TURBO_SPEED,
)
from .configuration import controller_mac, make_client, zone_config
from .coordinator import GreeDuctedCoordinator, ZoneSnapshot, fan_change_error
from .protocol import master_mode
from .limits import target_limit, target_limits
from .exceptions import GreeCommunicationError, GreeError
from .room_targets import TargetRange, room_targets
from .temperature import decode_setpoint, is_bit

_LOGGER = logging.getLogger(__name__)
_HAS_NATIVE_TEMPERATURE = hasattr(ClimateEntity, "native_temperature_unit")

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
        vol.Optional(CONF_ALWAYS_OPEN, default=False): cv.boolean,
        vol.Optional(CONF_MIN_TEMP): target_limit,
        vol.Optional(CONF_MAX_TEMP): target_limit,
        vol.Optional(CONF_TIMEOUT, default=DEFAULT_TIMEOUT): vol.Coerce(float),
        vol.Optional(CONF_TARGET_TEMP_STEP): vol.Coerce(float),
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
    mac = controller_mac(config[CONF_MAC])
    if any(
        entry.data.get(CONF_DUCTED)
        and entry.unique_id == mac
        and entry.state is ConfigEntryState.LOADED
        for entry in hass.config_entries.async_entries(DOMAIN)
    ):
        return
    encryption_version = config[CONF_ENCRYPTION_VERSION]
    uid = config[CONF_UID]
    controller_key = (host, port, mac, encryption_version, uid)

    domain_data = hass.data.setdefault(DOMAIN, {})
    # Use all declarations so a limit set only on the master also applies to
    # rooms loaded before it. Do not let the first platform decide the range.
    zones = domain_data.get(DATA_YAML_CONTROLLERS, {}).get(mac, [config])
    try:
        limits = target_limits(*zones)
    except ValueError as err:
        raise HomeAssistantError(str(err)) from err
    coordinators: dict[tuple[Any, ...], GreeDuctedCoordinator] = domain_data.setdefault(
        DATA_COORDINATORS, {}
    )
    coordinator = coordinators.get(controller_key)
    if coordinator is None:
        coordinator = GreeDuctedCoordinator(hass, make_client(config))
        coordinators[controller_key] = coordinator
        coordinator.start()

    zone_id = config[CONF_ZONE_ID]
    coordinator.register_zone(zone_config(config))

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

    async_add_entities([_zone_entity(coordinator, config, limits)])


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[GreeDuctedCoordinator],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Publish the controller and each room using the same identities as YAML."""
    coordinator = entry.runtime_data
    limits = target_limits(entry.options)
    master = _zone_entity(coordinator, entry.data[CONF_MASTER], limits)
    await master.async_setup_controller_device(entry.entry_id)
    async_add_entities([master])
    for subentry in entry.subentries.values():
        async_add_entities(
            [_zone_entity(coordinator, subentry.data, limits)],
            config_subentry_id=subentry.subentry_id,
        )


def _zone_entity(
    coordinator: GreeDuctedCoordinator,
    config: Mapping[str, Any],
    limits: Mapping[str, float],
) -> GreeDuctedClimate:
    return GreeDuctedClimate(
        coordinator=coordinator,
        name=config[CONF_NAME],
        mac=coordinator.client.mac,
        zone_id=config[CONF_ZONE_ID],
        master=config.get(CONF_MASTER, False),
        min_temp=limits[CONF_MIN_TEMP],
        max_temp=limits[CONF_MAX_TEMP],
        target_temperature_step=config.get(CONF_TARGET_TEMP_STEP),
        temp_sensor_entity_id=config.get(CONF_TEMP_SENSOR),
        disable_available_check=config.get(CONF_DISABLE_AVAILABLE_CHECK, False),
    )


class GreeDuctedClimate(CoordinatorEntity[GreeDuctedCoordinator], ClimateEntity):
    """A master or room-zone climate entity."""

    _attr_should_poll = False
    if _HAS_NATIVE_TEMPERATURE:
        _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    else:
        _attr_temperature_unit = UnitOfTemperature.CELSIUS

    def __init__(
        self,
        *,
        coordinator: GreeDuctedCoordinator,
        name: str,
        mac: str,
        zone_id: int,
        master: bool,
        target_temperature_step: float | None,
        temp_sensor_entity_id: str | None,
        disable_available_check: bool,
        min_temp: float = DEFAULT_MIN_TEMP,
        max_temp: float = DEFAULT_MAX_TEMP,
    ) -> None:
        super().__init__(coordinator)
        self._attr_name = name
        self._attr_unique_id = f"climate.gree_{mac}_{zone_id}"
        self._zone_id = zone_id
        self._master = master
        self._configured_min = DEFAULT_MIN_TEMP if master else min_temp
        self._configured_max = DEFAULT_MAX_TEMP if master else max_temp
        self._configured_step = target_temperature_step
        self._temp_sensor_entity_id = temp_sensor_entity_id
        self._disable_available_check = disable_available_check
        self._external_temperature: float | None = None

    @property
    def _always_open(self) -> bool:
        return self.coordinator.zone_always_open(self._zone_id)

    @property
    def _targets(self) -> TargetRange:
        return room_targets(
            {} if self._master else self.coordinator.master_values,
            self._configured_min,
            self._configured_max,
        )

    @property
    def min_temp(self) -> float:
        return self._targets.minimum

    @property
    def max_temp(self) -> float:
        return self._targets.maximum

    @property
    def hvac_modes(self) -> list[HVACMode]:
        """Reflect changes to the panel designation after each poll."""
        if self._master:
            # HA validates against this list before dispatch. Keep Auto listed
            # so the fresh Save check can explain why a request was blocked.
            return [
                HVACMode.AUTO,
                HVACMode.COOL,
                HVACMode.HEAT,
                HVACMode.DRY,
                HVACMode.FAN_ONLY,
                HVACMode.OFF,
            ]
        return [HVACMode.AUTO] if self._always_open else [HVACMode.OFF, HVACMode.AUTO]

    async def async_setup_controller_device(self, entry_id: str) -> None:
        """Cache controller details on the master before HA registers it."""
        version = await self.coordinator.async_read_firmware_version(self._zone_id)
        # Omit unknown firmware so a failed read preserves the registry value.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name=self._attr_name,
            manufacturer="Gree",
            model="Ducted zone controller",
            **({"sw_version": version} if version is not None else {}),
        )

    @property
    def available(self) -> bool:
        """Return per-zone availability unless explicitly disabled."""
        if self._disable_available_check:
            return True
        return self.coordinator.zone_available(self._zone_id)

    @property
    def native_current_temperature(self) -> float | None:
        """Return an explicitly configured external sensor temperature."""
        return self._external_temperature

    @property
    def native_target_temperature(self) -> float | None:
        """Return the decoded zone setpoint."""
        if self._master or self._targets.reason:
            return self._targets.fixed
        snapshot = self._snapshot()
        return decode_setpoint(snapshot.values) if snapshot else None

    if not _HAS_NATIVE_TEMPERATURE:
        current_temperature = native_current_temperature
        target_temperature = native_target_temperature

    @property
    def target_temperature_step(self) -> float:
        """HA displays the step directly in the user's selected units."""
        if self._configured_step is not None:
            return self._configured_step
        if (
            is_bit(self._value("StFahFlg"))
            and self.hass.config.units.temperature_unit == UnitOfTemperature.CELSIUS
        ):
            return 0.5
        return DEFAULT_TARGET_TEMP_STEP

    @property
    def extra_state_attributes(self) -> dict[str, str | float] | None:
        """Report the panel unit independently of HA's display preference."""
        if not self._master and (reason := self._targets.reason):
            attrs: dict[str, str | float] = {"temperature_lock": reason}
            if self._targets.fixed is not None:
                attrs["fixed_target_celsius"] = self._targets.fixed
            return attrs
        unit = self._value("TemUnit")
        if self._master and is_bit(unit):
            return {"controller_temperature_unit": "Fahrenheit" if unit else "Celsius"}
        return None

    @property
    def hvac_mode(self) -> HVACMode:
        """Return the current master or zone mode."""
        if not self._master:
            return HVACMode.OFF if self._value("Pow") == 0 else HVACMode.AUTO
        snapshot = self._snapshot()
        mode = master_mode(snapshot.values) if snapshot is not None else None
        return HVACMode(mode) if mode is not None else HVACMode.OFF

    def _fan_change_error(self, fan_mode: str | None = None) -> str | None:
        snapshot = self._snapshot()
        return fan_change_error(
            snapshot.values if snapshot else {},
            turbo=fan_mode == "Turbo",
            quiet=fan_mode == "Quiet",
        )

    @property
    def fan_modes(self) -> list[str] | None:
        """Allow ordinary fan preselection while off, including after Dry."""
        if not self._master or self._fan_change_error():
            return None
        return [mode for mode in FAN_MODES if not self._fan_change_error(mode)]

    @property
    def fan_mode(self) -> str | None:
        """Return the master fan mode."""
        modes = self.fan_modes
        if modes is None:
            return None
        quiet = self._value("Quier")
        if isinstance(quiet, (int, float)) and quiet >= 1:
            return "Quiet" if "Quiet" in modes else None
        speed = self._value("WdSpd")
        if isinstance(speed, int) and 0 <= speed <= TURBO_SPEED:
            mode = FAN_MODES[speed]
            return mode if mode in modes else None
        return None

    @property
    def supported_features(self) -> ClimateEntityFeature:
        features = ClimateEntityFeature(0)
        if not self._always_open:
            features |= ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        if not self._master:
            if not self._targets.reason:
                features |= ClimateEntityFeature.TARGET_TEMPERATURE
            return features
        if self.fan_modes is not None:
            features |= ClimateEntityFeature.FAN_MODE
        return features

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
        if self._always_open and kwargs.get("hvac_mode") == HVACMode.OFF:
            raise HomeAssistantError("Cannot turn off an always-open room")
        temperature = kwargs.get(ATTR_TEMPERATURE)
        if temperature is None or self._master or self._value("Pow") == 0:
            return
        temperature = float(temperature)
        if not self.min_temp <= temperature <= self.max_temp:
            raise HomeAssistantError(
                f"Temperature must be between {self.min_temp:g} and {self.max_temp:g}°C"
            )
        try:
            await self.coordinator.async_set_zone_temperature(
                self._zone_id, temperature, minimum=self._configured_min, maximum=self._configured_max
            )
        except GreeCommunicationError:
            raise HomeAssistantError("Unable to reach the Gree controller") from None
        except GreeError as err:
            raise HomeAssistantError(
                f"Unable to update Gree zone {self._zone_id}: {err}"
            ) from err

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode not in self.hvac_modes:
            raise HomeAssistantError(f"Unsupported HVAC mode: {hvac_mode}")
        if hvac_mode == HVACMode.OFF:
            await self._async_command({"Pow": 0})
            return
        if self._master:
            await self._async_command({"Pow": 1, "Mod": MASTER_MODE_CODES[hvac_mode]})
        else:
            await self._async_command({"Pow": 1})

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        if not self._master or fan_mode not in FAN_MODES:
            raise HomeAssistantError(f"Unsupported fan mode: {fan_mode}")
        if error := self._fan_change_error(fan_mode):
            raise HomeAssistantError(error)
        if fan_mode == "Quiet":
            await self._async_command({"WdSpd": 1, "Quier": 1})
        else:
            await self._async_command(
                {"WdSpd": FAN_MODES.index(fan_mode), "Quier": 0}
            )

    async def async_turn_on(self) -> None:
        await self._async_command({"Pow": 1})

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)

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
