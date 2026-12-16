"""Home Assistant setup wizard for Gree ducted zone controllers."""

import re
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_MAC, CONF_NAME, CONF_PORT, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import config_validation as cv, selector

from .climate import PLATFORM_SCHEMA
from .configuration import CONTROLLER_FIELDS, ZONE_FIELDS, controller_mac, make_client
from .const import (
    CONF_ALWAYS_OPEN,
    CONF_DUCTED,
    CONF_ENCRYPTION_KEY,
    CONF_ENCRYPTION_VERSION,
    CONF_MASTER,
    CONF_MAX_TEMP,
    CONF_MIN_TEMP,
    CONF_OPEN_ZONE_ID,
    CONF_OPEN_ZONE_NAME,
    CONF_TEMP_SENSOR,
    CONF_ZONE_ID,
    DATA_YAML_CONTROLLERS,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    DOMAIN,
    MAX_TARGET_C,
    MIN_TARGET_C,
    TARGET_LIMIT_STEP_C,
    ZONE_SUBENTRY,
)
from .exceptions import GreeCommunicationError, GreeEncryptionError, GreeError
from .limits import target_limits
from .protocol import GreeDuctedClient

try:
    from probatio import Invalid as InvalidSchema
except ImportError:
    InvalidSchema = vol.Invalid


def _limit_fields(options: Mapping[str, Any]) -> dict:
    """Show Celsius bounds even when Home Assistant displays Fahrenheit."""
    limits = target_limits(options)
    return {
        vol.Required(key, default=limits[key]): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=MIN_TARGET_C,
                max=MAX_TARGET_C,
                step=TARGET_LIMIT_STEP_C,
                unit_of_measurement=UnitOfTemperature.CELSIUS,
                mode=selector.NumberSelectorMode.BOX,
            )
        )
        for key in (CONF_MIN_TEMP, CONF_MAX_TEMP)
    }


CONTROLLER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): cv.string,
        vol.Optional(CONF_MAC): cv.string,
        vol.Optional(CONF_NAME, default="Gree Zone Controller"): cv.string,
        **_limit_fields({}),
        vol.Optional("advanced"): section(
            vol.Schema(
                {
                    vol.Optional(CONF_PORT, default=DEFAULT_PORT): cv.port,
                    vol.Optional(CONF_ENCRYPTION_VERSION, default="1"): vol.In(["1", "2"]),
                    vol.Optional(CONF_ENCRYPTION_KEY): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                }
            ),
            {"collapsed": True},
        ),
    }
)
ROOM_FIELDS = vol.Schema(
    {
        vol.Required(CONF_NAME): cv.string,
        vol.Optional(CONF_TEMP_SENSOR): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor")
        ),
    }
)
NUMBERED_ROOM = ROOM_FIELDS.extend(
    {
        vol.Required(CONF_ZONE_ID): vol.All(vol.Coerce(int), vol.Range(min=1, max=99)),
    }
)
ROOM_SCHEMA = NUMBERED_ROOM.extend({vol.Optional(CONF_ALWAYS_OPEN, default=False): bool})


def _room_error(data: Mapping[str, Any], occupied: set[int]) -> dict[str, str]:
    if not data[CONF_NAME].strip():
        return {CONF_NAME: "name_required"}
    if data.get(CONF_ZONE_ID) in occupied:
        return {CONF_ZONE_ID: "duplicate_zone"}
    return {}


def _zone_subentry(data: dict[str, Any]) -> config_entries.ConfigSubentryData:
    return {
        "subentry_type": ZONE_SUBENTRY,
        "title": data[CONF_NAME],
        "data": data,
        "unique_id": str(data[CONF_ZONE_ID]),
    }


class GreeDuctedConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Set up a controller interactively or stage a move from YAML."""

    VERSION = 1

    def __init__(self) -> None:
        self._controller: dict[str, Any] = {}
        self._limits: dict[str, float] = {}
        self._client: GreeDuctedClient | None = None
        self._rooms: list[config_entries.ConfigSubentryData] = []
        self._pending_rooms: list[int] = []
        self._room_names: dict[int, str | None] = {}
        self._open_zone: int | None = None
        self._open_name: str | None = None

    @property
    def _yaml_controllers(self) -> dict[str, list[dict[str, Any]]]:
        return self.hass.data.get(DOMAIN, {}).get(DATA_YAML_CONTROLLERS, {})

    async def async_step_user(self, user_input=None):
        """Choose between a fresh setup and importing existing YAML."""
        choices = ["connect"]
        if self._yaml_controllers:
            choices.append("import_yaml")
        if len(choices) > 1:
            return self.async_show_menu(step_id="user", menu_options=choices)
        return await self.async_step_connect()

    async def async_step_connect(self, user_input=None):
        """Find and check the controller at the selected address."""
        errors = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            mac = user_input.get(CONF_MAC, "").strip()
            name = user_input.get(CONF_NAME, "Gree Zone Controller").strip()
            advanced = user_input.get("advanced", {})
            port = advanced.get(CONF_PORT, DEFAULT_PORT)
            encryption = int(advanced.get(CONF_ENCRYPTION_VERSION, "1"))
            key = advanced.get(CONF_ENCRYPTION_KEY) or None
            try:
                self._limits = target_limits(user_input)
            except ValueError:
                errors["base"] = "invalid_limits"
            if not host or any(c.isspace() for c in host) or "/" in host:
                errors[CONF_HOST] = "invalid_host"
            if not name:
                errors[CONF_NAME] = "name_required"
            if key and len(key.encode()) != 16:
                errors["base"] = "invalid_key"
            if not errors and not mac:
                try:
                    mac = await GreeDuctedClient.async_discover_mac(
                        host, port, timeout=DEFAULT_TIMEOUT, encryption_version=encryption
                    )
                except GreeError:
                    errors[CONF_MAC] = "mac_required"
            mac = controller_mac(mac)
            if not errors and not re.fullmatch(r"[0-9a-f]{12}", mac):
                errors[CONF_MAC] = "invalid_mac"
            if not errors:
                if mac in self._yaml_controllers:
                    return self.async_abort(reason="use_yaml_import")
                await self.async_set_unique_id(mac)
                self._abort_if_unique_id_configured()
                self._controller = {
                    CONF_DUCTED: True,
                    CONF_HOST: host,
                    CONF_MAC: mac,
                    CONF_PORT: port,
                    CONF_ENCRYPTION_VERSION: encryption,
                    CONF_MASTER: {CONF_NAME: name, CONF_ZONE_ID: 0, CONF_MASTER: True},
                }
                if key:
                    self._controller[CONF_ENCRYPTION_KEY] = key
                self._client = make_client(self._controller)
                try:
                    await self._client.async_validate_zone(0, master=True)
                except GreeCommunicationError:
                    errors["base"] = "cannot_connect"
                except GreeEncryptionError:
                    errors["base"] = "encryption_failed"
                except GreeError:
                    errors["base"] = "invalid_controller"
                else:
                    return await self.async_step_select_rooms()

        return self.async_show_form(
            step_id="connect",
            data_schema=self.add_suggested_values_to_schema(CONTROLLER_SCHEMA, user_input or {}),
            errors=errors,
        )

    async def async_step_select_rooms(self, user_input=None):
        """Offer only room numbers reported by the connected controller."""
        if user_input is not None:
            self._open_name = user_input.get(CONF_OPEN_ZONE_NAME, "").strip()
            selected = user_input.get("zones", [])
            self._pending_rooms = [
                zone for zone in self._pending_rooms if str(zone) in selected
            ]
            if self._pending_rooms:
                return await self.async_step_name_room()
            return await self.async_step_rooms()

        try:
            source = self._client
            assert source is not None
            self._room_names, designations = await source.async_discover_room_names()
            self._open_zone = next(iter(designations)) if len(designations) == 1 else None
            self._pending_rooms = list(self._room_names)
        except GreeError:
            # Some controllers support status reads but not subDev.
            return await self.async_step_rooms()
        if not self._pending_rooms and self._open_zone is None:
            return await self.async_step_rooms()
        options = {
            str(zone): f"Zone {zone} · {name}" if name else f"Zone {zone}"
            for zone, name in self._room_names.items()
        }
        fields = {}
        if options:
            fields[vol.Optional("zones", default=list(options))] = cv.multi_select(options)
        if self._open_zone is not None:
            label = options.get(str(self._open_zone))
            if label:
                notice = f"{label} is always open. Home Assistant will block closing it."
            else:
                name = await source.async_read_open_zone_name(self._open_zone)
                label = f"Zone {self._open_zone}"
                if name:
                    label += f" · {name}"
                else:
                    fields[vol.Optional(CONF_OPEN_ZONE_NAME)] = cv.string
                notice = (
                    f"The panel marks {label} as always open. "
                    "No room controller was discovered for it. Only the master diagnostic "
                    "sensor will show this zone."
                )
        elif designations:
            notice = "Open zone readings disagree. Check the panel and mark protected rooms manually."
        else:
            notice = "No open zone detected. You can mark protected rooms manually."
        return self.async_show_form(
            step_id="select_rooms",
            description_placeholders={"open_zone": notice},
            data_schema=vol.Schema(fields),
        )

    async def async_step_name_room(self, user_input=None):
        """Name each selected room, allowing an unresponsive room to be skipped."""
        zone_id = self._pending_rooms[0]
        errors = {}
        if user_input is not None:
            data = {**user_input, CONF_ZONE_ID: zone_id}
            if not data.pop("skip", False):
                errors = await self._async_add_room(data)
            if not errors:
                self._pending_rooms.pop(0)
                if self._pending_rooms:
                    return await self.async_step_name_room()
                return await self.async_step_rooms()
        fields = {vol.Optional("skip", default=False): bool}
        if self._open_zone is None:
            fields[vol.Optional(CONF_ALWAYS_OPEN, default=False)] = bool
        return self.async_show_form(
            step_id="name_room",
            description_placeholders={"zone_id": str(zone_id)},
            data_schema=self.add_suggested_values_to_schema(
                ROOM_FIELDS.extend(fields),
                user_input or {CONF_NAME: self._room_names[zone_id] or f"Zone {zone_id}"},
            ),
            errors=errors,
        )

    async def async_step_rooms(self, user_input=None):
        """Let the installer add rooms individually or finish setup."""
        return self.async_show_menu(
            step_id="rooms",
            menu_options=["add_room", "finish"],
            description_placeholders={"count": str(len(self._rooms))},
        )

    async def async_step_add_room(self, user_input=None):
        """Add a room by its wall controller number."""
        errors = {}
        if user_input is not None:
            errors = await self._async_add_room(user_input)
            if not errors:
                return await self.async_step_rooms()
        return self.async_show_form(
            step_id="add_room",
            data_schema=self.add_suggested_values_to_schema(
                NUMBERED_ROOM if self._open_zone else ROOM_SCHEMA, user_input or {}
            ),
            errors=errors,
        )

    async def _async_add_room(self, data: dict[str, Any]) -> dict[str, str]:
        """Validate a manual or discovered room without sending any HVAC command."""
        errors = _room_error(data, {room["data"][CONF_ZONE_ID] for room in self._rooms})
        if errors:
            return errors
        try:
            assert self._client is not None
            await self._client.async_validate_zone(data[CONF_ZONE_ID], master=False)
        except GreeError:
            return {"base": "invalid_room"}
        self._rooms.append(_zone_subentry({**data, CONF_NAME: data[CONF_NAME].strip()}))
        return {}

    async def async_step_finish(self, user_input=None):
        """Save the controller only after its setup is complete."""
        options = dict(self._limits)
        if self._open_zone and self._open_name:
            options.update({CONF_OPEN_ZONE_ID: self._open_zone, CONF_OPEN_ZONE_NAME: self._open_name})
        return self.async_create_entry(
            title=self._controller[CONF_MASTER][CONF_NAME],
            data=self._controller,
            options=options,
            subentries=self._rooms,
        )

    async def async_step_import_yaml(self, user_input=None):
        """Copy the controller and all its existing zone settings."""
        if user_input is None:
            choices = []
            for mac, zones in self._yaml_controllers.items():
                name = next(
                    (zone.get(CONF_NAME) for zone in zones if zone.get(CONF_MASTER)), None
                ) or "Gree"
                choices.append(selector.SelectOptionDict(value=mac, label=f"{name} ({mac})"))
            return self.async_show_form(
                step_id="import_yaml",
                data_schema=vol.Schema(
                    {vol.Required(CONF_MAC): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=choices)
                    )}
                ),
            )

        mac = user_input[CONF_MAC]
        await self.async_set_unique_id(mac)
        self._abort_if_unique_id_configured()
        try:
            zones = [PLATFORM_SCHEMA(zone) for zone in self._yaml_controllers[mac]]
        except (KeyError, InvalidSchema):
            return self.async_abort(reason="invalid_yaml")

        masters = [zone for zone in zones if zone[CONF_MASTER]]
        if len(masters) != 1 or len({zone[CONF_ZONE_ID] for zone in zones}) != len(zones):
            return self.async_abort(reason="invalid_yaml")
        master = masters[0]
        shared_fields = [field for field in CONTROLLER_FIELDS if field != CONF_MAC]
        if any(zone.get(field) != master.get(field) for zone in zones for field in shared_fields):
            return self.async_abort(reason="inconsistent_yaml")
        try:
            self._limits = target_limits(*zones)
        except ValueError:
            return self.async_abort(reason="invalid_yaml_limits")

        self._controller = {field: master[field] for field in shared_fields if field in master}
        self._controller.update({
            CONF_DUCTED: True,
            CONF_MAC: mac,
            CONF_MASTER: {field: master[field] for field in ZONE_FIELDS if field in master},
        })
        self._rooms = [
            _zone_subentry({field: zone[field] for field in ZONE_FIELDS if field in zone})
            for zone in zones if not zone[CONF_MASTER]
        ]
        return await self.async_step_confirm_import()

    async def async_step_confirm_import(self, user_input=None):
        """Leave YAML running until the installer removes it and restarts."""
        if user_input is not None:
            return await self.async_step_finish()
        return self.async_show_form(
            step_id="confirm_import",
            description_placeholders={"count": str(len(self._rooms))},
        )

    @classmethod
    @callback
    def async_supports_options_flow(cls, config_entry):
        """Only offer settings for ducted controllers."""
        return bool(config_entry.data.get(CONF_DUCTED))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Edit room target limits and the open zone label."""
        return GreeOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry):
        """Expose room management on this controller's device page."""
        return {ZONE_SUBENTRY: GreeRoomFlow} if config_entry.data.get(CONF_DUCTED) else {}


class GreeOptionsFlow(config_entries.OptionsFlow):
    """Edit controller-wide settings and reload through the entry listener."""

    async def async_step_init(self, user_input=None):
        options = dict(self.config_entry.options)
        fields = _limit_fields(options)
        zone = (
            self.config_entry.runtime_data.open_zone
            if self.config_entry.state is config_entries.ConfigEntryState.LOADED else None
        )
        allow_name = (
            zone is not None
            and not self.config_entry.runtime_data.open_zone_name
            and all(room.data[CONF_ZONE_ID] != zone for room in self.config_entry.subentries.values())
        )
        if allow_name:
            fields[vol.Optional(CONF_OPEN_ZONE_NAME)] = cv.string
            if options.get(CONF_OPEN_ZONE_ID) != zone:
                options.pop(CONF_OPEN_ZONE_NAME, None)
                options.pop(CONF_OPEN_ZONE_ID, None)
        errors = {}
        if user_input is not None:
            try:
                limits = target_limits(user_input)
            except ValueError:
                errors["base"] = "invalid_limits"
            else:
                if allow_name:
                    name = user_input.get(CONF_OPEN_ZONE_NAME, "").strip()
                    options.pop(CONF_OPEN_ZONE_NAME, None)
                    options.pop(CONF_OPEN_ZONE_ID, None)
                    if name:
                        options.update({CONF_OPEN_ZONE_ID: zone, CONF_OPEN_ZONE_NAME: name})
                return self.async_create_entry(data={**options, **limits}, title="")
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields), user_input or options
            ),
            errors=errors,
        )


def _manual_protection(schema: vol.Schema, enabled: bool = False) -> vol.Schema:
    """Keep manual protection in advanced settings after setup."""
    return schema.extend({
        vol.Optional("advanced"): section(
            vol.Schema({vol.Optional(CONF_ALWAYS_OPEN, default=enabled): bool}),
            {"collapsed": not enabled},
        )
    })


class GreeRoomFlow(config_entries.ConfigSubentryFlow):
    """Add or edit a room on an existing controller."""

    async def async_step_user(self, user_input=None):
        """Validate and add a new zone."""
        errors = {}
        entry = self._get_entry()
        if entry.state is not config_entries.ConfigEntryState.LOADED:
            return self.async_abort(reason="controller_unavailable")
        if user_input is not None:
            occupied = {zone.data[CONF_ZONE_ID] for zone in entry.subentries.values()}
            occupied.add(entry.data[CONF_MASTER][CONF_ZONE_ID])
            errors = _room_error(user_input, occupied)
            if not errors:
                try:
                    await entry.runtime_data.async_validate_room(user_input[CONF_ZONE_ID])
                except GreeError:
                    errors["base"] = "invalid_room"
                else:
                    if any(zone.data[CONF_ZONE_ID] == user_input[CONF_ZONE_ID]
                           for zone in entry.subentries.values()):
                        errors[CONF_ZONE_ID] = "duplicate_zone"
                    else:
                        data = {**user_input, CONF_NAME: user_input[CONF_NAME].strip()}
                        data.update(data.pop("advanced", {}))
                        return self.async_create_entry(
                            title=data[CONF_NAME],
                            data=data,
                            unique_id=str(user_input[CONF_ZONE_ID]),
                        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                _manual_protection(NUMBERED_ROOM), user_input or {}
            ),
            errors=errors,
        )

    async def async_step_reconfigure(self, user_input=None):
        """Edit room settings while retaining the zone number."""
        subentry = self._get_reconfigure_subentry()
        errors = {}
        if user_input is not None:
            errors = _room_error(user_input, set())
            if not errors:
                data = {**subentry.data, CONF_NAME: user_input[CONF_NAME].strip()}
                data.update(user_input.get("advanced", {}))
                data.pop(CONF_TEMP_SENSOR, None)
                if CONF_TEMP_SENSOR in user_input:
                    data[CONF_TEMP_SENSOR] = user_input[CONF_TEMP_SENSOR]
                return self.async_update_and_abort(
                    self._get_entry(), subentry, title=data[CONF_NAME], data=data
                )
        # A name-only edit must not clear existing protection.
        always_open = subentry.data.get(CONF_ALWAYS_OPEN, False)
        schema = _manual_protection(ROOM_FIELDS, always_open)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input if user_input is not None else subentry.data
            ),
            errors=errors,
        )
