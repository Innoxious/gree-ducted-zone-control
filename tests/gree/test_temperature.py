"""Offline temperature conversion, action routing and controller verification."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import voluptuous as vol
from gree_hass_import import load_protocol_modules

protocol, exceptions = load_protocol_modules()
from staged_gree.temperature import decode_setpoint, encode_setpoint  # noqa: E402

MASTER = {"Pow": 1, "Mod": 4, "WdSpd": 1, "Quier": 0, "TemUnit": 0}
ROOM = {"Pow": 1, "StTem": 3, "StFahFlg": 1, "TemUnit": 0}


@pytest.fixture
def coordinator(runtime_modules, monkeypatch):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "COMMAND_VERIFY_DELAY_SECONDS", 0)
    client = protocol.GreeDuctedClient("127.0.0.1", 7000, "001122334455", timeout=1)
    client.async_set_options = AsyncMock()
    coordinator = module.GreeDuctedCoordinator(SimpleNamespace(), client)
    coordinator.register_zone(module.ZoneConfig(0, True, 3))
    coordinator.register_zone(module.ZoneConfig(1, False, 3))
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


def test_celsius_half_degrees_and_legacy_fallback():
    for step in range(29):
        target = 16 + step / 2
        pair = encode_setpoint(target, ROOM)
        assert pair == {"StTem": step // 2, "StFahFlg": step % 2}
        assert decode_setpoint(pair) == target
    assert decode_setpoint({"StTem": 4}) == 20
    assert encode_setpoint(18.2, {"StTem": 4}) == {"StTem": 2}
    assert encode_setpoint(18.3, ROOM) == {"StTem": 2, "StFahFlg": 1}


def test_fahrenheit_panel_examples_and_full_round_trip():
    # Panel observations in Twintop/ha-gree-zone-controller 91ee956, docs/PROTOCOL.md.
    examples = {64: (2, 0), 66: (3, 0), 67: (3, 1), 70: (5, 1), 72: (6, 1)}
    current = {**ROOM, "TemUnit": 1}
    for fahrenheit in range(61, 87):
        native = (fahrenheit - 32) * 5 / 9
        pair = encode_setpoint(native, current)
        assert decode_setpoint({**current, **pair}) == pytest.approx(native)
        if fahrenheit in examples:
            assert (pair["StTem"], pair["StFahFlg"]) == examples[fahrenheit]
    assert encode_setpoint(21, current) == {"StTem": 5, "StFahFlg": 1}


def test_fahrenheit_writes_and_readback_from_gree_plus():
    """Check both directions against the 5001 room picker's TempDataFRec."""
    # Ordered by whole °F, starting at 61. Each pair is (StTem, StFahFlg).
    pairs = [
        (0, 0), (1, 0), (1, 1), (2, 0), (2, 1), (3, 0), (3, 1), (4, 0),
        (5, 0), (5, 1), (6, 0), (6, 1), (7, 0), (7, 1), (8, 0), (8, 1),
        (9, 0), (10, 0), (10, 1), (11, 0), (11, 1), (12, 0), (12, 1),
        (13, 0), (13, 1), (14, 0),
    ]
    for fahrenheit, (raw, bit) in zip(range(61, 87), pairs, strict=True):
        native = (fahrenheit - 32) * 5 / 9
        pair = {"StTem": raw, "StFahFlg": bit}
        assert encode_setpoint(native, {**ROOM, "TemUnit": 1}) == pair
        assert decode_setpoint({**pair, "TemUnit": 1}) == pytest.approx(native)


@pytest.mark.parametrize("fahrenheit,raw", [(61, 0), (68, 4), (77, 9), (86, 14)])
def test_legacy_fahrenheit_flag_decodes_but_fails_exact_verification(
    coordinator, fahrenheit, raw
):
    master = {**MASTER, "TemUnit": 1}
    before = {**ROOM, "TemUnit": 1}
    legacy = {**before, "StTem": raw, "StFahFlg": 1}
    target = (fahrenheit - 32) * 5 / 9
    assert decode_setpoint(legacy) == pytest.approx(target)
    coordinator.client.async_get_status = AsyncMock(
        side_effect=[master, before, legacy, legacy]
    )
    with pytest.raises(exceptions.GreeCommandVerificationError, match="temperature"):
        asyncio.run(
            coordinator.async_set_zone_temperature(1, target, minimum=16, maximum=30)
        )
    coordinator.client.async_set_options.assert_awaited_once_with(
        1, {"StTem": raw, "StFahFlg": 0}
    )
    assert coordinator.client.async_get_status.await_count == 4
    assert coordinator.zone_snapshot(1).values == legacy


@pytest.mark.parametrize(
    "before,target,command",
    [
        (ROOM, 19, {"StTem": 3, "StFahFlg": 0}),
        (ROOM, 18.5, {"StTem": 2, "StFahFlg": 1}),
        ({**ROOM, "TemUnit": 1}, 18.5, {"StTem": 2, "StFahFlg": 1}),
        ({**ROOM, "TemUnit": 1}, 19, {"StTem": 3, "StFahFlg": 0}),
        ({**ROOM, "TemUnit": 1}, 20, {"StTem": 4, "StFahFlg": 0}),
        ({"Pow": 1, "StTem": 4}, 19, {"StTem": 3}),
    ],
)
def test_setpoint_uses_fresh_unit_and_only_writes_target(
    coordinator, before, target, command
):
    cached = {**before, "StTem": 0}
    if "TemUnit" in before:
        cached["TemUnit"] = 1 - before["TemUnit"]
    coordinator._publish_zone_readback(1, cached)
    after = {**before, **command, "Demand": 7}
    master = {**MASTER, "TemUnit": before.get("TemUnit", 0)}
    coordinator.client.async_get_status = AsyncMock(side_effect=[master, before, after])
    asyncio.run(coordinator.async_set_zone_temperature(1, target, minimum=16, maximum=21))
    coordinator.client.async_set_options.assert_awaited_once_with(1, command)
    assert coordinator.zone_snapshot(1).values == after


@pytest.mark.parametrize(
    "final,settled",
    [
        (ROOM, False),
        ({**ROOM, "StFahFlg": 0}, True),
        ({**ROOM, "StFahFlg": 0, "TemUnit": 1}, False),
        ({**ROOM, "StFahFlg": 0, "StTem": 4}, False),
        ({**ROOM, "StFahFlg": False}, False),
        ({"Pow": 1, "StTem": 3, "TemUnit": 0}, False),
    ],
)
def test_bit_and_unit_verified_without_replay(coordinator, final, settled):
    coordinator.client.async_get_status = AsyncMock(side_effect=[MASTER, ROOM, ROOM, final])
    if settled:
        asyncio.run(coordinator.async_set_zone_temperature(1, 19, minimum=16, maximum=21))
    else:
        with pytest.raises(
            exceptions.GreeCommandVerificationError, match="temperature"
        ):
            asyncio.run(coordinator.async_set_zone_temperature(1, 19, minimum=16, maximum=21))
    coordinator.client.async_set_options.assert_awaited_once_with(
        1, {"StTem": 3, "StFahFlg": 0}
    )
    assert coordinator.zone_snapshot(1).values == final


@pytest.mark.parametrize("power", [0, 1])
def test_power_changes_send_no_temperature_fields(coordinator, power):
    before = {**ROOM, "Pow": 1 - power, "TemUnit": 1}
    after = {**before, "Pow": power, "StTem": 4}
    coordinator.client.async_get_status = AsyncMock(side_effect=[before, after])
    asyncio.run(coordinator.async_set_zone_options(1, {"Pow": power}))
    coordinator.client.async_set_options.assert_awaited_once_with(1, {"Pow": power})


def test_off_at_fresh_read_skips_setpoint(coordinator):
    coordinator._publish_zone_readback(1, ROOM)
    off = {**ROOM, "Pow": 0}
    coordinator.client.async_get_status = AsyncMock(side_effect=[MASTER, off])
    asyncio.run(coordinator.async_set_zone_temperature(1, 19, minimum=16, maximum=21))
    coordinator.client.async_set_options.assert_not_awaited()
    assert coordinator.zone_snapshot(1).values == off


@pytest.mark.parametrize(
    "current",
    [
        {**ROOM, "TemUnit": 2},
        {**ROOM, "StFahFlg": "1"},
        {**ROOM, "StTem": None},
        {**ROOM, "StTem": -1},
        {**ROOM, "StTem": 15},
        {"Pow": 1, "StTem": 4, "TemUnit": 1},
        {"Pow": 1, "StTem": 4},
    ],
)
def test_malformed_or_disappearing_temperature_fields_block_writes(
    coordinator, current
):
    coordinator._publish_zone_readback(1, ROOM)
    coordinator.client.async_get_status = AsyncMock(side_effect=[MASTER, current])
    with pytest.raises(exceptions.GreeProtocolError):
        asyncio.run(coordinator.async_set_zone_temperature(1, 19, minimum=16, maximum=21))
    coordinator.client.async_set_options.assert_not_awaited()


@pytest.mark.parametrize("changes", [{"StTem": 4}, {"StFahFlg": 1}, {"TemUnit": 1}])
def test_reject_partial_raw_changes(coordinator, changes):
    coordinator.client.async_get_status = AsyncMock(side_effect=[MASTER, ROOM])
    with pytest.raises(exceptions.GreeProtocolError):
        asyncio.run(coordinator.async_set_zone_options(1, changes))
    coordinator.client.async_set_options.assert_not_awaited()


@pytest.mark.parametrize("name,code", [("Celsius", 0), ("Fahrenheit", 1)])
def test_master_unit_action_writes_only_unit_and_refreshes(
    coordinator, runtime_modules, name, code
):
    _, services, validation_error = runtime_modules
    targets = {"climate.master": (coordinator, 0), "climate.room": (coordinator, 1)}
    actions = {}

    def register(domain, action, handler, **kwargs):
        actions[domain, action] = handler, kwargs["schema"]

    hass = SimpleNamespace(
        data={"gree": {"query_targets": targets}},
        services=SimpleNamespace(async_register=register),
    )
    services.async_setup_services(hass)
    handler, schema = actions["gree", "set_controller_temperature_unit"]
    with pytest.raises(vol.Invalid):
        schema({"entity_id": "climate.master", "unit": "Kelvin"})
    with pytest.raises(validation_error):
        asyncio.run(
            handler(
                SimpleNamespace(data={"entity_id": "climate.unknown", "unit": name})
            )
        )
    with pytest.raises(RuntimeError, match="master"):
        asyncio.run(
            handler(SimpleNamespace(data={"entity_id": "climate.room", "unit": name}))
        )
    coordinator.client.async_set_options.assert_not_awaited()

    before = {**MASTER, "TemUnit": 1 - code}
    after = {**MASTER, "TemUnit": code, "Pow": 0}
    coordinator.client.async_get_status = AsyncMock(side_effect=[before, before, after])
    call = SimpleNamespace(data=schema({"entity_id": "climate.master", "unit": name}))
    asyncio.run(handler(call))
    coordinator.client.async_set_options.assert_awaited_once_with(0, {"TemUnit": code})
    assert coordinator.zone_snapshot(0).values == after
    coordinator.async_request_refresh.assert_awaited_once()

    coordinator.client.async_get_status = AsyncMock(
        side_effect=exceptions.GreeTimeoutError("private endpoint")
    )
    with pytest.raises(RuntimeError, match="Unable to reach") as caught:
        asyncio.run(handler(call))
    assert "private endpoint" not in str(caught.value)


def test_master_unit_unavailable_or_ignored(coordinator):
    legacy = {k: v for k, v in MASTER.items() if k != "TemUnit"}
    coordinator.client.async_get_status = AsyncMock(
        side_effect=[legacy, MASTER, MASTER, legacy]
    )
    with pytest.raises(exceptions.GreeProtocolError):
        asyncio.run(coordinator.async_set_controller_unit(0, 1))
    coordinator.client.async_set_options.assert_not_awaited()
    with pytest.raises(
        exceptions.GreeCommandVerificationError, match="temperature unit"
    ):
        asyncio.run(coordinator.async_set_controller_unit(0, 1))
    coordinator.client.async_set_options.assert_awaited_once_with(0, {"TemUnit": 1})
    assert coordinator.zone_snapshot(0).values == legacy
    coordinator.async_request_refresh.assert_not_awaited()


@pytest.mark.parametrize(
    "master,room,target,reason",
    [
        ({**MASTER, "TemUnit": 1}, ROOM, 20, "disagree"),
        (MASTER, {**ROOM, "TemUnit": 1}, 20, "disagree"),
        ({**MASTER, "TemUnit": 1}, {"Pow": 1, "StTem": 3}, 20, "disagree"),
        ({**MASTER, "Mod": 5}, ROOM, 20.5, "Auto"),
        ({**MASTER, "Mod": 0}, ROOM, 20.5, "Auto"),
        ({**MASTER, "TemUnit": 1}, {**ROOM, "TemUnit": 1}, 21, "limits"),
        (MASTER, {"Pow": 1, "StTem": 4}, 18.5, "limits"),
    ],
)
def test_native_target_respects_auto_and_representable_limits(
    coordinator, master, room, target, reason
):
    coordinator.client.async_get_status = AsyncMock(side_effect=[master, room])
    minimum = 16 if target != 18.5 else 18.5
    maximum = 21
    with pytest.raises(exceptions.GreeProtocolError, match=reason):
        asyncio.run(coordinator.async_set_zone_temperature(
            1, target, minimum=minimum, maximum=maximum
        ))
    coordinator.client.async_set_options.assert_not_awaited()


@pytest.mark.parametrize(
    "extra,expected",
    [
        ({"Mod": 1}, (18, 21)),
        ({"Mod": 3}, (18, 21)),
        ({"Mod": 2}, (16, 19)),
        ({"Mod": 4}, (16, 21)),
        ({"Mod": 1, "EnSvSt": 0}, (16, 21)),
        ({"Mod": 2, "Pow": 0}, (16, 21)),
        ({"Mod": 2, "HeatSvStTemMax": 14}, (16, 21)),
        ({"Mod": 1, "TemUnit": 1, "CSvStTemMinFlg": 1}, ((65 - 32) * 5 / 9, 21)),
    ],
)
def test_active_panel_limits_can_only_narrow_room_range(extra, expected):
    from staged_gree.room_targets import room_targets

    state = {**MASTER, "EnSvSt": 1, "HeatSvStTemMax": 3, "CoolSvStTemMin": 2, **extra}
    limits = room_targets(state, 16, 21)
    assert (limits.minimum, limits.maximum) == pytest.approx(expected)
    assert limits.reason is None


@pytest.mark.parametrize(
    "extra,reason",
    [
        ({"Mod": 2, "OMod": 1}, "Holiday"),
        ({"Mod": 3, "LowDeHumi": 1}, "Dry"),
        ({"Mod": 1, "Demand": 1, "InProtocol": 20}, "I-Demand"),
        ({"Mod": 2, "EnSvSt": 1}, "Cannot read"),
        ({"Mod": 1, "EnSvSt": 1, "CoolSvStTemMin": 7}, "conflict"),
        ({"Mod": 3, "EnSvSt": 1, "CoolSvStTemMin": 5}, "between"),
    ],
)
def test_fresh_panel_restriction_prevents_write(coordinator, extra, reason):
    coordinator._publish_zone_readback(0, MASTER)
    coordinator.client.async_get_status = AsyncMock(side_effect=[{**MASTER, **extra}, ROOM])
    with pytest.raises(exceptions.GreeProtocolError, match=reason):
        asyncio.run(coordinator.async_set_zone_temperature(1, 20, minimum=16, maximum=21))
    coordinator.client.async_set_options.assert_not_awaited()
    assert coordinator.master_values == {**MASTER, **extra}


def test_demand_at_protocol_21_retains_room_control():
    from staged_gree.room_targets import room_targets

    assert room_targets({**MASTER, "Mod": 1, "Demand": 1, "InProtocol": 21}).reason is None


def test_fresh_save_blocks_auto_and_raw_room_bypass(coordinator):
    master = {**MASTER, "Mod": 2, "EnSvSt": 1, "HeatSvStTemMax": 3}
    coordinator.client.async_get_status = AsyncMock(side_effect=[master, master, ROOM])
    with pytest.raises(exceptions.GreeProtocolError, match="Auto"):
        asyncio.run(coordinator.async_set_zone_options(0, {"Pow": 1, "Mod": 5}))
    with pytest.raises(exceptions.GreeProtocolError, match="between"):
        asyncio.run(coordinator.async_set_zone_options(1, {"StTem": 4, "StFahFlg": 0}))
    coordinator.client.async_set_options.assert_not_awaited()
