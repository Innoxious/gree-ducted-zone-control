"""Offline Save controls for the ducted master and their verified writes."""

import asyncio
import importlib.util
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from gree_hass_import import load_protocol_modules

protocol, exceptions = load_protocol_modules()
from staged_gree.energy import COOL_MIN, HEAT_MAX, decode_energy  # noqa: E402

ENERGY = {
    "TemUnit": 0,
    "EnSvSt": 1,
    "HeatSvStTemMax": 6,
    "CoolSvStTemMin": 8,
    "HSvStTemMaxFlg": 0,
    "CSvStTemMinFlg": 0,
}
ON = {"Pow": 1, "Mod": 2, "WdSpd": 1, "Quier": 0, **ENERGY}
OFF = {**ON, "EnSvSt": 0}


@pytest.fixture
def coordinator(runtime_modules, monkeypatch):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "COMMAND_VERIFY_DELAY_SECONDS", 0)
    client = protocol.GreeDuctedClient("127.0.0.1", 7000, "001122334455", timeout=1)
    client.async_get_status = AsyncMock()
    client.async_set_options = AsyncMock()
    coordinator = module.GreeDuctedCoordinator(SimpleNamespace(), client)
    coordinator.register_zone(module.ZoneConfig(0, True, 3))
    coordinator.register_zone(module.ZoneConfig(1, False, 3))
    return coordinator


@pytest.mark.parametrize("missing", ENERGY)
def test_no_defaults_for_omitted_settings(coordinator, missing):
    current = dict(ON)
    del current[missing]
    coordinator._publish_zone_readback(0, ON)
    coordinator.client.async_get_status.return_value = current
    with pytest.raises(exceptions.GreeProtocolError, match="complete"):
        asyncio.run(coordinator.async_set_energy_limit(HEAT_MAX, 23))
    assert coordinator.energy_settings is None
    assert coordinator.zone_available(0)
    coordinator.client.async_set_options.assert_not_awaited()


@pytest.mark.parametrize(
    "field,value",
    [
        ("EnSvSt", True), ("EnSvSt", 2), (HEAT_MAX, 15), (HEAT_MAX, 6.0),
        (COOL_MIN, -1), (COOL_MIN, False), ("TemUnit", 1), ("TemUnit", False),
        ("HSvStTemMaxFlg", 0.0), ("CSvStTemMinFlg", None),
        ("Pow", 0), ("Pow", True), ("Mod", 0), ("Mod", 5), ("Mod", 1.0), ("Mod", 9),
    ],
)
def test_unsupported_fresh_state_prevents_writes(coordinator, field, value):
    current = {**OFF, field: value}
    coordinator._publish_zone_readback(0, OFF)
    coordinator.client.async_get_status.return_value = current
    with pytest.raises(exceptions.GreeProtocolError):
        asyncio.run(coordinator.async_set_energy_saving(True))
    assert coordinator.zone_snapshot(0).values == current
    coordinator.client.async_set_options.assert_not_awaited()


@pytest.mark.parametrize(
    "field,value",
    [
        ("EnSvSt", 17), ("StTem", 20), (HEAT_MAX, 15), (COOL_MIN, 31),
        (HEAT_MAX, 21.5), (COOL_MIN, True), (HEAT_MAX, "22"),
        (HEAT_MAX, float("nan")), (COOL_MIN, float("inf")),
    ],
)
def test_invalid_limit_rejected_before_io(coordinator, field, value):
    with pytest.raises(exceptions.GreeProtocolError):
        asyncio.run(coordinator.async_set_energy_limit(field, value))
    coordinator.client.async_get_status.assert_not_awaited()
    coordinator.client.async_set_options.assert_not_awaited()


def test_switch_requires_boolean_and_registered_zone_zero_master(coordinator):
    with pytest.raises(exceptions.GreeProtocolError):
        asyncio.run(coordinator.async_set_energy_saving(1))
    coordinator._zones.pop(0)
    coordinator._publish_zone_readback(1, ON)
    assert coordinator.energy_settings is None
    with pytest.raises(exceptions.GreeProtocolError, match="master"):
        asyncio.run(coordinator.async_set_energy_saving(False))
    coordinator.client.async_get_status.assert_not_awaited()
    coordinator.client.async_set_options.assert_not_awaited()


@pytest.mark.parametrize("mode", [1, 2, 3, 4])
def test_toggle_writes_only_save_and_preserves_limits(coordinator, mode):
    off, on = ({**state, "Mod": mode} for state in (OFF, ON))
    coordinator.client.async_get_status.side_effect = [off, on, on, off]

    async def run():
        await coordinator.async_set_energy_saving(True)
        assert coordinator.energy_settings.enabled
        await coordinator.async_set_energy_saving(False)
        assert not coordinator.energy_settings.enabled

    asyncio.run(run())
    assert coordinator.client.async_set_options.await_args_list == [
        call(0, {"EnSvSt": 1}), call(0, {"EnSvSt": 0})
    ]


@pytest.mark.parametrize("field,value", [(HEAT_MAX, 16), (COOL_MIN, 30.0)])
def test_limit_edit_preserves_fresh_peer_and_only_writes_once(coordinator, field, value):
    # The two modes are independent, so the ceiling can exceed the floor.
    current = {**ON, HEAT_MAX: 10, COOL_MIN: 3, "HSvStTemMaxFlg": 1}
    coordinator._publish_zone_readback(0, OFF)
    applied = {**current, field: int(value) - 16}
    statuses = iter([current, current, applied])

    async def status(zone_id, columns):
        assert coordinator._request_lock.locked()
        assert zone_id == 0
        return next(statuses)

    coordinator.client.async_get_status = status
    asyncio.run(coordinator.async_set_energy_limit(field, value))
    coordinator.client.async_set_options.assert_awaited_once_with(
        0, {field: applied[field]}
    )
    assert coordinator.zone_snapshot(0).values == applied


def test_disabled_at_fresh_read_never_reenabled_by_number(coordinator):
    coordinator._publish_zone_readback(0, ON)
    coordinator.client.async_get_status.side_effect = [OFF, {**OFF, HEAT_MAX: 7}]
    asyncio.run(coordinator.async_set_energy_limit(HEAT_MAX, 23))
    assert not coordinator.energy_settings.enabled
    coordinator.client.async_set_options.assert_awaited_once_with(0, {HEAT_MAX: 7})


def test_unchanged_request_publishes_without_sending(coordinator):
    coordinator.client.async_get_status.return_value = ON
    asyncio.run(coordinator.async_set_energy_limit(HEAT_MAX, 22))
    assert coordinator.energy_settings == decode_energy(ON)
    coordinator.client.async_set_options.assert_not_awaited()


def test_toggle_detects_changed_stored_limits_without_restoring_them(coordinator):
    actual = {**ON, COOL_MIN: 0}
    coordinator.client.async_get_status.side_effect = [OFF, actual, actual]
    with pytest.raises(exceptions.GreeCommandVerificationError, match="cooling"):
        asyncio.run(coordinator.async_set_energy_saving(True))
    assert coordinator.energy_settings.cool_min == 16
    coordinator.client.async_set_options.assert_awaited_once_with(0, {"EnSvSt": 1})


@pytest.mark.parametrize(
    "change,label",
    [
        ({"EnSvSt": 0}, "energy saving"),
        ({"EnSvSt": True}, "energy saving"),
        ({HEAT_MAX: 7.0}, "heating limit"),
        ({COOL_MIN: 2}, "cooling and drying limit"),
        ({"TemUnit": 1}, "temperature unit"),
        ({"HSvStTemMaxFlg": None}, "heating limit flag"),
    ],
)
def test_unexpected_readback_raises_without_replay(coordinator, change, label):
    actual = {**ON, HEAT_MAX: 7, **change}
    coordinator.client.async_get_status.side_effect = [ON, ON, actual]
    with pytest.raises(exceptions.GreeCommandVerificationError, match=label):
        asyncio.run(coordinator.async_set_energy_limit(HEAT_MAX, 23))
    assert coordinator.zone_snapshot(0).values == actual
    coordinator.client.async_set_options.assert_awaited_once()
    assert not coordinator._request_lock.locked()


def test_concurrent_number_actions_use_latest_limits(coordinator):
    actual = dict(ON)

    async def read(zone_id, columns):
        snapshot = dict(actual)
        await asyncio.sleep(0)
        return snapshot

    async def write(zone_id, options):
        assert coordinator._request_lock.locked()
        actual.update(options)

    coordinator.client.async_get_status.side_effect = read
    coordinator.client.async_set_options.side_effect = write

    async def run():
        await asyncio.gather(
            coordinator.async_set_energy_limit(HEAT_MAX, 20),
            coordinator.async_set_energy_limit(COOL_MIN, 25),
        )

    asyncio.run(run())
    assert actual == {**ON, HEAT_MAX: 4, COOL_MIN: 9}
    assert coordinator.client.async_set_options.await_count == 2


def test_config_entities_share_master_and_read_only_on_setup(coordinator, monkeypatch):
    """Load just the two platform modules against the small HA interface fakes."""
    class CoordinatorEntity:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

    monkeypatch.setattr(
        sys.modules["homeassistant.helpers.update_coordinator"],
        "CoordinatorEntity", CoordinatorEntity, raising=False,
    )
    for name, members in {
        "components.number": {
            "NumberEntity": object,
            "NumberMode": SimpleNamespace(BOX="box"),
        },
        "components.switch": {"SwitchEntity": object},
        "config_entries": {"ConfigEntry": object},
        "const": {
            "EntityCategory": SimpleNamespace(CONFIG="config"),
            "UnitOfTemperature": SimpleNamespace(CELSIUS="°C"),
        },
        "helpers.device_registry": {"DeviceInfo": dict},
        "helpers.entity_platform": {"AddConfigEntryEntitiesCallback": object},
    }.items():
        monkeypatch.setitem(sys.modules, f"homeassistant.{name}", SimpleNamespace(**members))

    entry = SimpleNamespace(entry_id="test", runtime_data=coordinator)
    entities = []
    for name in ("switch", "number"):
        spec = importlib.util.find_spec(f"staged_gree.{name}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        asyncio.run(module.async_setup_entry(None, entry, entities.extend))
    switch, heat, cool = entities
    assert len({entity._attr_unique_id for entity in entities}) == 3
    for entity in entities:
        assert entity._attr_device_info["identifiers"] == {("gree", "test")}
        assert entity._attr_entity_category == "config"
        assert not entity.available
    assert switch.is_on is heat.native_value is cool.native_value is None
    coordinator._publish_zone_readback(0, OFF)
    assert all(entity.available for entity in entities)
    assert switch.is_on is False
    assert (heat.native_value, cool.native_value) == (22, 24)
    for limit in (heat, cool):
        assert limit._attr_native_unit_of_measurement == "°C"
        assert (limit._attr_native_min_value, limit._attr_native_max_value) == (16, 30)
        assert limit._attr_native_step == 1
    coordinator.client.async_get_status.assert_not_awaited()
    coordinator.client.async_set_options.assert_not_awaited()

    changed = {**ON, COOL_MIN: 10}
    coordinator.client.async_get_status.side_effect = [
        OFF, ON, ON, changed, changed, {**changed, "EnSvSt": 0}
    ]
    asyncio.run(switch.async_turn_on())
    assert switch.is_on is True
    asyncio.run(cool.async_set_native_value(26))
    assert (heat.native_value, cool.native_value) == (22, 26)
    asyncio.run(switch.async_turn_off())
    assert switch.is_on is False
    coordinator._publish_zone_readback(0, {**OFF, "TemUnit": 1})
    assert not any(entity.available for entity in entities)
