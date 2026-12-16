"""Exercise setup, room management and YAML handoff on real Home Assistant.

Run with the official Home Assistant container and the repository mounted at /src.
"""

import asyncio
import base64
import json
import logging
import shutil
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad
from homeassistant import bootstrap, config_entries, data_entry_flow, loader
from homeassistant.components.climate import DATA_COMPONENT, ClimateEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry, entity_registry
from homeassistant.setup import async_setup_component

from custom_components.gree.const import FAN_MODES, GENERIC_ECB_KEY

MAC = "001122334455"
SESSION_KEY = b"test fixture key"
MASTER = {"Pow": 1, "Mod": 4, "WdSpd": 1, "Quier": 0}
ROOM = {"Pow": 1, "StTem": 4, "StFahFlg": 0, "TemUnit": 0}
SOURCE = Path(__file__).resolve().parents[2] / "custom_components/gree"
TCP_HOST = "127.0.0.1"


class SimulatedController(asyncio.DatagramProtocol):
    """Respond to the packets used by validation and normal polling."""

    def connection_made(self, transport):
        self.transport = transport
        self.commands = 0
        self.firmware_reads = 0
        self.discoveries = 0
        self.supports_discovery = False
        self.open_zone = None

    def datagram_received(self, payload, address):
        request = json.loads(payload)
        key = GENERIC_ECB_KEY if request.get("i") == 1 else SESSION_KEY
        if request["t"] == "scan":
            key = GENERIC_ECB_KEY
            response = {"t": "dev", "mac": MAC}
        else:
            decoded = unpad(
                AES.new(key, AES.MODE_ECB).decrypt(base64.b64decode(request["pack"])), 16
            )
            message = json.loads(decoded)
            if message["t"] == "bind":
                response = {"t": "bindOk", "r": 200, "key": SESSION_KEY.decode()}
            elif message["t"] == "subDev":
                self.discoveries += 1
                if not self.supports_discovery:
                    return
                response = {
                    "t": "subList",
                    "list": [{"mac": MAC + suffix} for suffix in ("00", "09", "02", "01")],
                }
            elif message["t"] == "status":
                zone = int(message["mac"][-2:])
                status = MASTER if zone == 0 else ROOM if zone in (1, 2) else {}
                if status and self.open_zone is not None:
                    status = {**status, "VavleAllOn": self.open_zone}
                if zone == 7:
                    status = {"RmType": 4, "RmNum": 0, "IntProVer": 2, "VavleAllOn": 7}
                if zone == 1:
                    status = {**status, "RmType": 6, "RmNum": 1, "MainConProVer": 2}
                elif zone == 2:
                    status = {**status, "RmType": 6, "RmNum": 0, "IntProVer": 1}
                if "hid" in message["cols"]:
                    self.firmware_reads += 1
                    if zone == 0 and self.firmware_reads == 1:
                        status = {**status, "hid": "000000000000+U-W05SAV1.27.bin"}
                columns = [column for column in message["cols"] if column in status]
                response = {"t": "dat", "r": 200, "cols": columns,
                            "dat": [status[column] for column in columns]}
            else:
                self.commands += 1
                return
        encrypted = AES.new(key, AES.MODE_ECB).encrypt(pad(json.dumps(response).encode(), 16))
        self.transport.sendto(
            json.dumps({"t": "pack", "pack": base64.b64encode(encrypted).decode()}).encode(),
            address,
        )


async def wait_for(predicate):
    async with asyncio.timeout(20):
        while not predicate():
            await asyncio.sleep(0.05)


@asynccontextmanager
async def running_hass(directory, config):
    hass = HomeAssistant(str(directory))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    assert await bootstrap.async_from_config_dict(config, hass)
    await hass.async_start()
    try:
        yield hass
    finally:
        await hass.async_stop(force=True)


async def setup_flow(hass):
    return await hass.config_entries.flow.async_init(
        "gree", context={"source": config_entries.SOURCE_USER}
    )


def check_diagnostics(hass, coordinator):
    """Exercise the platforms and dynamic capabilities on a real HA state machine."""
    registry = entity_registry.async_get(hass)
    master = "climate.gree_zone_controller"
    room = "climate.first_room"
    status = {
        **MASTER, "Mod": 1, "TemUnit": 0, "EnSvSt": 1, "HeatSvStTemMax": 3,
        "CoolSvStTemMin": 2, "HSvStTemMaxFlg": 0, "CSvStTemMinFlg": 0, "AllErr": 0,
    }
    coordinator._publish_zone_readback(0, status)
    for domain, suffix, expected in [
        ("binary_sensor", "gree_ducted_" + MAC + "_problem", "off"),
        ("switch", MAC + "_energy_saving", "on"),
        ("number", MAC + "_energy_saving_heat_max", "19"),
        ("number", MAC + "_energy_saving_cool_min", "18"),
    ]:
        entity = registry.async_get_entity_id(domain, "gree", suffix)
        assert registry.async_get(entity).device_id == registry.async_get(master).device_id
        assert hass.states.is_state(entity, expected), hass.states.get(entity)
    assert "auto" in hass.states.get(master).attributes["hvac_modes"]
    assert hass.states.get(room).attributes["min_temp"] == 18
    coordinator._publish_zone_readback(0, {**status, "Mod": 2})
    assert hass.states.get(room).attributes["max_temp"] == 19
    for mode, flag, fixed in [(2, "OMod", 8), (3, "LowDeHumi", 12)]:
        coordinator._publish_zone_readback(0, {**status, "Mod": mode, flag: 1})
        attrs = hass.states.get(room).attributes
        assert attrs["fixed_target_celsius"] == fixed
        assert not attrs["supported_features"] & ClimateEntityFeature.TARGET_TEMPERATURE
    coordinator._publish_zone_readback(0, MASTER)
    assert "temperature_lock" not in hass.states.get(room).attributes


async def check_auto_mode(hass, coordinator):
    """Master Auto owns room targets, while room Auto only enables the room."""
    master = "climate.gree_zone_controller"
    room = "climate.first_room"
    target = ClimateEntityFeature.TARGET_TEMPERATURE
    # Exercise HA's service validation as well as the integration. A hidden
    # Auto option would produce HA's generic unsupported-mode error instead.
    saving = {**MASTER, "Mod": 1, "EnSvSt": 1}
    for cached in (0, 1):
        coordinator._publish_zone_readback(0, {**saving, "EnSvSt": cached})
        with (
            patch.object(coordinator.client, "async_get_status", return_value=saving),
            patch.object(coordinator.client, "async_set_options") as send,
        ):
            try:
                await hass.services.async_call(
                    "climate", "set_hvac_mode",
                    {"entity_id": master, "hvac_mode": "auto"}, blocking=True,
                )
            except HomeAssistantError as error:
                assert "Auto is unavailable while Energy saving (Save) is on" in str(error)
                assert "Turn off Energy saving" in str(error)
            else:
                raise AssertionError("Master Auto accepted while Save was active")
            send.assert_not_awaited()
            assert hass.states.is_state(master, "cool")
    for code in (5, 0):
        coordinator._publish_zone_readback(0, {**MASTER, "Mod": code})
        assert hass.states.is_state(master, "auto")
        assert hass.states.is_state(room, "auto")
        attributes = hass.states.get(room).attributes
        assert not attributes["supported_features"] & target
        assert attributes.get("temperature") is None

        coordinator._publish_zone_readback(0, {**MASTER, "Pow": 0, "Mod": code})
        assert hass.states.is_state(master, "off")
        assert hass.states.is_state(room, "auto")
        attributes = hass.states.get(room).attributes
        assert attributes["supported_features"] & target
        assert attributes["temperature"] == 20

    coordinator._publish_zone_readback(0, {**MASTER, "Mod": 5})
    coordinator._publish_zone_readback(1, {**ROOM, "Pow": 0})
    assert hass.states.is_state(room, "off")
    with patch.object(coordinator, "async_set_zone_options") as command:
        for entity, zone, mode, changes in [
            (room, 1, "auto", {"Pow": 1}),
            (master, 0, "auto", {"Pow": 1, "Mod": 5}),
            (master, 0, "off", {"Pow": 0}),
        ]:
            await hass.services.async_call(
                "climate", "set_hvac_mode",
                {"entity_id": entity, "hvac_mode": mode}, blocking=True,
            )
            command.assert_awaited_once_with(zone, changes)
            command.reset_mock()
    coordinator._publish_zone_readback(1, ROOM)
    coordinator._publish_zone_readback(0, MASTER)


async def check_fan_modes(hass, coordinator):
    """Verify HA state and fan actions across externally reported mode changes."""
    master = "climate.gree_zone_controller"

    async def set_fan(speed):
        await hass.services.async_call(
            "climate", "set_fan_mode",
            {"entity_id": master, "fan_mode": speed}, blocking=True,
        )

    async def reject_fan(speed):
        with patch.object(coordinator, "async_set_zone_options") as command:
            try:
                await set_fan(speed)
            except HomeAssistantError:
                command.assert_not_awaited()
                return
            raise AssertionError(f"Unexpectedly accepted {speed}")

    for power, mode, expected, special in [
        (1, 3, "dry", {}),
        (1, 1, "cool", {}),
        (1, 2, "heat", {"OMod": 1}),
        (1, 2, "heat", {"OMod": 0}),
        (1, 1, "cool", {"Demand": 1, "InProtocol": 21}),
        (1, 5, "auto", {"Demand": 0}),
        (1, 0, "auto", {}),
        (1, 3, "dry", {}),
        (0, 3, "off", {}),
        (0, 1, "off", {}),
        (1, 4, "fan_only", {}),
    ]:
        current = {**MASTER, "Pow": power, "Mod": mode, **special}
        coordinator._publish_zone_readback(0, current)
        state = hass.states.get(master)
        assert state.state == expected, state
        attributes = state.attributes
        fan_supported = attributes["supported_features"] & ClimateEntityFeature.FAN_MODE
        if expected == "dry" or special.get("OMod") or special.get("Demand"):
            assert not fan_supported
            assert "fan_modes" not in attributes and "fan_mode" not in attributes
            if expected == "dry":
                room = hass.states.get("climate.first_room").attributes
                assert room["supported_features"] & ClimateEntityFeature.TARGET_TEMPERATURE
                assert room["temperature"] == 20
            for speed in ("Low", "Quiet", "Turbo"):
                await reject_fan(speed)
            continue

        turbo_allowed = expected in ("auto", "cool", "heat", "fan_only")
        quiet_allowed = expected in ("auto", "cool", "heat")
        assert fan_supported and attributes["fan_modes"] == [
            speed for speed in FAN_MODES
            if (speed != "Turbo" or turbo_allowed) and (speed != "Quiet" or quiet_allowed)
        ]
        assert attributes["fan_mode"] == "Low"
        for speed, allowed, changes in [
            ("Low", True, {"WdSpd": 1, "Quier": 0}),
            ("Quiet", quiet_allowed, {"WdSpd": 1, "Quier": 1}),
            ("Turbo", turbo_allowed, {"WdSpd": 6, "Quier": 0}),
        ]:
            if allowed:
                with patch.object(coordinator, "async_set_zone_options") as command:
                    await set_fan(speed)
                    command.assert_awaited_once_with(0, changes)
            else:
                await reject_fan(speed)
            coordinator._publish_zone_readback(0, {**current, **changes})
            reported = hass.states.get(master).attributes.get("fan_mode")
            assert reported == (speed if allowed else None)
    coordinator._publish_zone_readback(0, MASTER)


async def check_always_open(hass, entity_id):
    """Verify the room's HA capabilities and reject close actions without writes."""
    attributes = hass.states.get(entity_id).attributes
    assert attributes["hvac_modes"] == ["auto"]
    assert attributes["supported_features"] & ClimateEntityFeature.TARGET_TEMPERATURE
    assert not attributes["supported_features"] & ClimateEntityFeature.TURN_OFF
    assert attributes["temperature"] == 20
    for action, data in (
        ("turn_off", {}),
        ("toggle", {}),
        ("set_hvac_mode", {"hvac_mode": "off"}),
        ("set_temperature", {"temperature": 19, "hvac_mode": "off"}),
    ):
        try:
            await hass.services.async_call(
                "climate", action, {"entity_id": entity_id, **data}, blocking=True,
            )
        except HomeAssistantError:
            continue
        raise AssertionError(f"Always-open room accepted {action}")


async def check_room_precision(hass, coordinator):
    """Exercise a protected room through HA with a simulated write and UDP readback."""
    room = "climate.first_room"
    assert hass.states.get(room).attributes["target_temp_step"] == 0.5

    async def apply_target(zone_id, fields):
        assert zone_id == 1
        ROOM.update(fields)

    with patch.dict(ROOM), patch.object(
        coordinator.client, "async_set_options", side_effect=apply_target
    ) as write:
        await hass.services.async_call(
            "climate", "set_temperature",
            {"entity_id": room, "temperature": 20.5}, blocking=True,
        )
        write.assert_awaited_once_with(1, {"StTem": 4, "StFahFlg": 1})
        assert hass.states.get(room).attributes["temperature"] == 20.5
    coordinator._publish_zone_readback(1, dict(ROOM))


async def check_room_limits(hass, entry):
    """Edit one controller, retaining the actual setpoint outside the new range."""
    rooms = ("climate.first_room", "climate.second_room")
    for room in rooms:
        await wait_for(lambda: hass.states.is_state(room, "auto"))
        attrs = hass.states.get(room).attributes
        assert (attrs["min_temp"], attrs["max_temp"]) == (16, 21)

    options = hass.config_entries.options
    flow = await options.async_init(entry.entry_id)
    assert flow["step_id"] == "init", flow
    for minimum in (20.25, 30):
        result = await options.async_configure(
            flow["flow_id"], {"min_temp": minimum, "max_temp": 30}
        )
        assert result["errors"] == {"base": "invalid_limits"}, result
    previous = entry.runtime_data
    result = await options.async_configure(
        flow["flow_id"], {"min_temp": 20.5, "max_temp": 30}
    )
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY, result
    await wait_for(lambda: entry.runtime_data is not previous)
    for room in rooms:
        await wait_for(lambda: hass.states.is_state(room, "auto"))
        attrs = hass.states.get(room).attributes
        assert (attrs["min_temp"], attrs["max_temp"]) == (20.5, 30), attrs
        assert attrs["temperature"] == 20

    entity = hass.data[DATA_COMPONENT].get_entity(rooms[0])
    with patch.object(entry.runtime_data, "async_set_zone_temperature") as send:
        for value in (20, 30.5):
            try:
                await entity.async_set_temperature(temperature=value)
            except HomeAssistantError:
                continue
            raise AssertionError(f"Room accepted {value}°C")
        send.assert_not_awaited()
        await entity.async_set_temperature(temperature=30)
        send.assert_awaited_once()
        send.assert_awaited_once_with(1, 30, minimum=20.5, maximum=30)


def suggested_name(flow):
    field = next(k for k in flow["data_schema"].schema if k == "name")
    return field.description["suggested_value"]


async def connect_controller(hass, port):
    flow = await setup_flow(hass)
    assert flow["step_id"] == "connect", flow
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"host": TCP_HOST, "advanced": {"port": port}}
    )


async def automatic_detection(hass, port, controller):
    """A logical open zone may have no addressable room controller."""
    controller.supports_discovery = True
    controller.open_zone = 7
    flow = await connect_controller(hass, port)
    assert "Zone 7 · Kitchen_1" in flow["description_placeholders"]["open_zone"]
    assert "open_zone_name" not in flow["data_schema"].schema
    assert flow["data_schema"]({})["zones"] == ["1", "2", "9"]
    configure = hass.config_entries.flow.async_configure
    flow_id = flow["flow_id"]
    form = await configure(flow_id, {"zones": ["1"]})
    assert "always_open" not in form["data_schema"].schema
    await configure(flow_id, {"name": "Office"})
    result = await configure(flow_id, {"next_step_id": "finish"})
    entry = result["result"]
    registry = entity_registry.async_get(hass)
    await wait_for(lambda: hass.states.is_state("climate.office", "auto"))
    sensor = registry.async_get_entity_id("sensor", "gree", f"{MAC}_always_open_zone")
    await wait_for(lambda: hass.states.is_state(sensor, "Zone 7 · Kitchen_1"))
    attrs = hass.states.get(sensor).attributes
    assert attrs["room_name"] == "Kitchen_1" and attrs["controller_discovered"] is False
    assert registry.async_get(sensor).device_id == registry.async_get("climate.gree_zone_controller").device_id
    assert len(hass.states.async_all("climate")) == 2
    assert "off" in hass.states.get("climate.office").attributes["hvac_modes"]
    options = hass.config_entries.options
    form = await options.async_init(entry.entry_id)
    assert "open_zone_name" not in form["data_schema"].schema
    previous = entry.runtime_data
    await options.async_configure(
        form["flow_id"], {"min_temp": 16, "max_temp": 22}
    )
    await wait_for(lambda: entry.runtime_data is not previous)
    await wait_for(lambda: hass.states.is_state(sensor, "Zone 7 · Kitchen_1"))
    assert hass.states.get(sensor).attributes["room_name"] == "Kitchen_1"
    controller.open_zone = 1
    await entry.runtime_data._async_interval_refresh(None)
    assert hass.states.is_state(sensor, "Zone 1 · Office_2")
    attrs = hass.states.get(sensor).attributes
    assert attrs["room_name"] == "Office_2" and attrs["controller_discovered"] is True
    await check_always_open(hass, "climate.office")
    assert controller.commands == 0
    assert await hass.config_entries.async_unload(entry.entry_id)


async def new_controller(hass, port, controller):
    # A timeout or an empty selection must leave manual setup available.
    result = await connect_controller(hass, port)
    assert result["step_id"] == "rooms", result
    hass.config_entries.flow.async_abort(result["flow_id"])
    controller.supports_discovery = True
    flow = await connect_controller(hass, port)
    assert flow["step_id"] == "select_rooms", flow
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"zones": []})
    assert result["step_id"] == "rooms", result
    hass.config_entries.flow.async_abort(flow["flow_id"])

    flow = await connect_controller(hass, port)
    assert flow["step_id"] == "select_rooms", flow
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"zones": ["9", "1"]}
    )
    assert result["step_id"] == "name_room" and result["description_placeholders"]["zone_id"] == "1"
    assert suggested_name(result) == "Office_2"
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"name": " "}
    )
    assert result["errors"] == {"name": "name_required"}, result
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"name": " First room ", "temp_sensor": "sensor.initial", "always_open": True}
    )
    assert result["step_id"] == "name_room" and result["description_placeholders"]["zone_id"] == "9"
    assert suggested_name(result) == "Zone 9"
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"name": "Unresponsive"}
    )
    assert result["errors"] == {"base": "invalid_room"}, result
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"name": "Unresponsive", "skip": True}
    )
    assert result["step_id"] == "rooms", result
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"next_step_id": "add_room"})
    assert result["step_id"] == "add_room", result
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"zone_id": 9, "name": "Unresponsive"}
    )
    assert result["errors"] == {"base": "invalid_room"}, result
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"zone_id": 1, "name": "Duplicate"}
    )
    assert result["errors"] == {"zone_id": "duplicate_zone"}, result
    # Finish from the menu after adding a second room.
    await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"zone_id": 2, "name": "Second room"}
    )
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"next_step_id": "finish"})
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY, result
    entry = result["result"]
    await wait_for(lambda: hass.states.is_state("climate.first_room", "auto"))
    assert hass.states.get("climate.first_room").attributes["temperature"] == 20
    assert entry.unique_id == MAC and len(entry.subentries) == 2
    assert hass.services.has_service("gree", "get_prop_values")
    master = entity_registry.async_get(hass).async_get("climate.gree_zone_controller")
    device = device_registry.async_get(hass).async_get(master.device_id)
    assert device.identifiers == {("gree", entry.entry_id)}
    assert device.sw_version == "1.27" and controller.firmware_reads == 1
    assert device.serial_number is None and not device.connections

    before = dict(entry.subentries)
    second = await setup_flow(hass)
    assert second["step_id"] == "connect", second
    hass.config_entries.flow.async_abort(second["flow_id"])
    assert dict(entry.subentries) == before
    assert len(hass.config_entries.async_entries("gree")) == 1
    check_diagnostics(hass, entry.runtime_data)
    await check_auto_mode(hass, entry.runtime_data)
    await check_fan_modes(hass, entry.runtime_data)
    await check_always_open(hass, "climate.first_room")
    assert "off" in hass.states.get("climate.second_room").attributes["hvac_modes"]
    await check_room_precision(hass, entry.runtime_data)
    await check_room_limits(hass, entry)

    subentries = hass.config_entries.subentries
    zone = next(subentry for subentry in entry.subentries.values() if subentry.unique_id == "1")
    assert zone.data["name"] == "First room" and zone.data["temp_sensor"] == "sensor.initial"
    assert "skip" not in zone.data
    previous_coordinator = entry.runtime_data
    reconfigure = await subentries.async_init(
        (entry.entry_id, "zone"), context={"source": "reconfigure", "subentry_id": zone.subentry_id}
    )
    assert reconfigure["data_schema"]({"name": "Renamed room", "advanced": {}})["advanced"]["always_open"] is True
    result = await subentries.async_configure(
        reconfigure["flow_id"],
        {"name": "Renamed room", "temp_sensor": "sensor.example", "advanced": {"always_open": False}},
    )
    assert result["reason"] == "reconfigure_successful", result
    await wait_for(lambda: entry.runtime_data is not previous_coordinator)
    await wait_for(lambda: hass.states.is_state("climate.first_room", "auto"))
    assert previous_coordinator._stopped
    assert zone.data["temp_sensor"] == "sensor.example"
    assert "off" in hass.states.get("climate.first_room").attributes["hvac_modes"]


    # The simulated module omitted hid on reload. Keep the last known version.
    assert device_registry.async_get(hass).async_get(device.id).sw_version == "1.27"
    hass.states.async_set("sensor.example", "12", {"unit_of_measurement": "°C"})
    await wait_for(
        lambda: hass.states.get("climate.first_room").attributes.get("current_temperature") == 12
    )

    other_zone = next(subentry for subentry in entry.subentries.values() if subentry.unique_id == "2")
    previous_coordinator = entry.runtime_data
    hass.config_entries.async_remove_subentry(entry, other_zone.subentry_id)
    await wait_for(lambda: hass.states.get("climate.second_room") is None)
    await wait_for(
        lambda: entry.state is config_entries.ConfigEntryState.LOADED
        and entry.runtime_data is not previous_coordinator
    )
    add = await subentries.async_init((entry.entry_id, "zone"), context={"source": "user"})
    result = await subentries.async_configure(
        add["flow_id"], {"zone_id": 2, "name": "Second room", "advanced": {"always_open": True}}
    )
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY, result
    await wait_for(lambda: hass.states.is_state("climate.second_room", "auto"))
    await check_always_open(hass, "climate.second_room")
    assert hass.states.get("climate.second_room").attributes["min_temp"] == 20.5
    # Existing installations predate both options.
    previous_coordinator = entry.runtime_data
    hass.config_entries.async_update_entry(
        entry, options={k: v for k, v in entry.options.items() if k not in ("min_temp", "max_temp")}
    )
    await wait_for(lambda: entry.runtime_data is not previous_coordinator)
    await wait_for(lambda: hass.states.is_state("climate.first_room", "auto"))
    attrs = hass.states.get("climate.first_room").attributes
    assert (attrs["min_temp"], attrs["max_temp"]) == (16, 21)
    coordinator = entry.runtime_data
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert coordinator._stopped
    assert not (hass.data["gree"]["query_targets"])


async def stage_import(hass):
    try:
        await wait_for(lambda: hass.states.is_state("climate.legacy_room", "auto"))
    except TimeoutError as err:
        states = [(state.entity_id, state.state) for state in hass.states.async_all("climate")]
        raise AssertionError(f"YAML climate entities did not load: {states}") from err
    registry = entity_registry.async_get(hass)
    assert hass.states.get("climate.legacy_room").attributes["max_temp"] == 24.5
    registry.async_update_entity("climate.legacy_room", name="Custom room label")
    flow = await setup_flow(hass)
    assert flow["step_id"] == "user", flow
    await hass.config_entries.flow.async_configure(flow["flow_id"], {"next_step_id": "import_yaml"})
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"mac": MAC})
    assert result["step_id"] == "confirm_import", result
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY, result
    entry = result["result"]
    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR
    assert hass.states.is_state("climate.legacy_room", "auto")
    assert registry.async_get("climate.legacy_room").config_entry_id is None
    assert len(hass.data["gree"]["coordinators"]) == 1
    return entry.entry_id


async def main():
    scenario = sys.argv[1]
    directory = Path(sys.argv[2])
    directory.mkdir(exist_ok=True)
    shutil.copytree(SOURCE, directory / "custom_components/gree", dirs_exist_ok=True)
    transport, controller = await asyncio.get_running_loop().create_datagram_endpoint(
        SimulatedController, local_addr=(TCP_HOST, 0)
    )
    try:
        port = transport.get_extra_info("sockname")[1]
        if scenario == "import":
            (directory / "controller_port").write_text(str(port))
        elif scenario == "after_import":
            transport.close()
            port = int((directory / "controller_port").read_text())
            transport, controller = await asyncio.get_running_loop().create_datagram_endpoint(
                SimulatedController, local_addr=(TCP_HOST, port)
            )

        configuration = {}
        if scenario == "import":
            configuration["climate"] = [
                {"platform": "gree", "host": TCP_HOST, "port": port, "mac": MAC,
                 "zone_id": 0, "master": True, "name": "Legacy master", "max_temp": 24.5},
                {"platform": "gree", "host": TCP_HOST, "port": port, "mac": MAC,
                 "zone_id": 1, "name": "Legacy room", "temp_sensor": "sensor.example",
                 "always_open": True},
            ]
        async with running_hass(directory, configuration) as hass:
            if scenario in ("wizard", "automatic"):
                assert await async_setup_component(hass, "gree", {})
                if scenario == "automatic":
                    await automatic_detection(hass, port, controller)
                else:
                    await new_controller(hass, port, controller)
            elif scenario == "import":
                entry_id = await stage_import(hass)
                (directory / "controller_entry").write_text(entry_id)
            else:
                await wait_for(lambda: hass.states.is_state("climate.legacy_room", "auto"))
                entry = hass.config_entries.async_get_entry((directory / "controller_entry").read_text())
                adopted = entity_registry.async_get(hass).async_get("climate.legacy_room")
                assert hass.states.get("climate.legacy_room").attributes["max_temp"] == 24.5
                assert adopted.unique_id == f"climate.gree_{MAC}_1"
                assert adopted.name == "Custom room label"
                assert adopted.config_entry_id == entry.entry_id
                assert adopted.config_subentry_id in entry.subentries
                assert entry.subentries[adopted.config_subentry_id].data["temp_sensor"] == "sensor.example"
                await check_always_open(hass, "climate.legacy_room")
                assert not hass.data["gree"].get("coordinators")
                assert hass.states.get("climate.legacy_room_2") is None
            assert controller.commands == 0
            assert controller.discoveries == {"wizard": 3, "automatic": 3}.get(scenario, 0)
            print(f"Passed Gree setup scenario: {scenario}")
    finally:
        transport.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    # These built-in integrations need a multicast-capable network interface.
    logging.getLogger("homeassistant.components.analytics").setLevel(logging.CRITICAL)
    logging.getLogger("homeassistant.components.marketplace").setLevel(logging.CRITICAL)
    asyncio.run(main())
