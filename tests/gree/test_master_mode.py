"""Master mode encoding and room control across controller mode changes."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from gree_hass_import import load_protocol_modules

protocol, exceptions = load_protocol_modules()

MASTER = {"Pow": 1, "Mod": 2, "WdSpd": 1, "Quier": 0}
ROOM = {"Pow": 1, "StTem": 4}


def make_coordinator(module, master_id=0):
    client = protocol.GreeDuctedClient("127.0.0.1", 7000, "001122334455", timeout=1)
    coordinator = module.GreeDuctedCoordinator(SimpleNamespace(), client)
    coordinator.register_zone(module.ZoneConfig(1, False, 3))
    if master_id is not None:
        coordinator.register_zone(module.ZoneConfig(master_id, True, 3))
    client.async_set_options = AsyncMock()
    return coordinator


@pytest.mark.parametrize(
    "code,name",
    [(0, "auto"), (1, "cool"), (2, "heat"), (3, "dry"), (4, "fan_only"), (5, "auto")],
)
def test_master_mode_decodes_power_before_retained_mode(code, name):
    assert protocol.master_mode({"Pow": 1, "Mod": code}) == name
    assert protocol.master_mode({"Pow": 0, "Mod": code}) == "off"


def test_master_mode_and_power_changes_never_restore_room_targets(runtime_modules):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    coordinator._publish_zone_readback(1, ROOM)
    auto = {**MASTER, "Mod": 5}
    off = {**auto, "Pow": 0}
    coordinator.client.async_get_status = AsyncMock(
        side_effect=[MASTER, auto, auto, off, off, MASTER]
    )

    async def run():
        await coordinator.async_set_zone_options(0, {"Pow": 1, "Mod": 5})
        assert coordinator.master_in_auto
        await coordinator.async_set_zone_options(0, {"Pow": 0})
        assert not coordinator.master_in_auto
        await coordinator.async_set_zone_options(0, {"Pow": 1, "Mod": 2})

    asyncio.run(run())
    assert coordinator.client.async_set_options.await_args_list == [
        call(0, auto),
        call(0, off),
        call(0, MASTER),
    ]
    assert coordinator.zone_snapshot(1).values == ROOM


def test_legacy_auto_is_read_only_and_verification_stays_exact(
    runtime_modules, monkeypatch
):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    legacy = {**MASTER, "Mod": 0}
    coordinator.client.async_get_status = AsyncMock(return_value=legacy)
    monkeypatch.setattr(module.asyncio, "sleep", AsyncMock())

    with pytest.raises(exceptions.GreeProtocolError):
        asyncio.run(coordinator.async_set_zone_options(0, {"Mod": 0}))
    coordinator.client.async_get_status.assert_not_awaited()
    with pytest.raises(exceptions.GreeCommandVerificationError, match="operating mode"):
        asyncio.run(coordinator.async_set_zone_options(0, {"Pow": 1, "Mod": 5}))

    coordinator.client.async_set_options.assert_awaited_once_with(
        0, {**MASTER, "Mod": 5}
    )
    assert coordinator.client.async_get_status.await_count == 3
    assert coordinator.zone_snapshot(0).values == legacy
    assert coordinator.master_in_auto


@pytest.mark.parametrize("code", [5, 0])
@pytest.mark.parametrize("changes", [{"StTem": 0}, {"Pow": 1, "StTem": 3}])
def test_fresh_master_auto_blocks_room_target_under_lock(
    runtime_modules, code, changes
):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module, master_id=7)
    coordinator._publish_zone_readback(7, MASTER)
    coordinator._publish_zone_readback(1, ROOM)
    assert not coordinator.master_in_auto

    async def status(zone, columns):
        assert coordinator._request_lock.locked()
        assert zone == 7
        return {**MASTER, "Mod": code}

    coordinator.client.async_get_status = status
    with pytest.raises(exceptions.GreeProtocolError, match="Auto"):
        asyncio.run(coordinator.async_set_zone_options(1, changes))

    assert coordinator.master_in_auto
    assert coordinator.zone_snapshot(1).values == ROOM
    assert not coordinator._request_lock.locked()
    coordinator.client.async_set_options.assert_not_awaited()


@pytest.mark.parametrize("power,code", [(1, 1), (1, 2), (1, 3), (1, 4), (0, 5), (0, 0)])
def test_fresh_master_allows_target_despite_cached_auto(runtime_modules, power, code):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    coordinator._publish_zone_readback(0, {**MASTER, "Mod": 5})
    master = {**MASTER, "Pow": power, "Mod": code}
    changed = {**ROOM, "StTem": 0}
    coordinator.client.async_get_status = AsyncMock(side_effect=[master, ROOM, changed])

    asyncio.run(coordinator.async_set_zone_options(1, {"StTem": 0}))

    reads = coordinator.client.async_get_status.await_args_list
    assert [request.args[0] for request in reads] == [0, 1, 1]
    coordinator.client.async_set_options.assert_awaited_once_with(1, {"StTem": 0})
    assert not coordinator.master_in_auto
    assert coordinator.zone_snapshot(0).values == master
    assert coordinator.zone_snapshot(1).values == changed


@pytest.mark.parametrize("power", [0, 1])
def test_auto_allows_room_power_without_restoring_targets(runtime_modules, power):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    coordinator._publish_zone_readback(0, {**MASTER, "Mod": 5})
    coordinator._publish_zone_readback(1, {**ROOM, "StTem": 1})
    current = {**ROOM, "Pow": 1 - power}
    changed = {**ROOM, "Pow": power}
    coordinator.client.async_get_status = AsyncMock(side_effect=[current, changed])

    asyncio.run(coordinator.async_set_zone_options(1, {"Pow": power}))

    coordinator.client.async_set_options.assert_awaited_once_with(1, {"Pow": power})
    assert coordinator.master_in_auto


@pytest.mark.parametrize(
    "reply",
    [
        {"Pow": 1, "WdSpd": 1, "Quier": 0},
        {**MASTER, "Mod": 9},
        {**MASTER, "Mod": None},
        {**MASTER, "Pow": None},
        exceptions.GreeTimeoutError("master unavailable"),
    ],
)
def test_bad_master_read_never_falls_back_to_cached_heat(
    runtime_modules, monkeypatch, reply
):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    coordinator._publish_zone_readback(0, MASTER)
    monkeypatch.setattr(module, "POLL_GAP_SECONDS", 0)
    coordinator.client.async_get_status = AsyncMock(side_effect=[reply, reply])

    with pytest.raises(exceptions.GreeError):
        asyncio.run(coordinator.async_set_zone_options(1, {"StTem": 3}))

    coordinator.client.async_set_options.assert_not_awaited()
    assert coordinator.zone_snapshot(0).values == MASTER


def test_room_only_yaml_checks_zone_zero_without_registering_it(runtime_modules):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module, master_id=None)
    coordinator.client.async_get_status = AsyncMock(return_value={**MASTER, "Mod": 5})

    with pytest.raises(exceptions.GreeProtocolError, match="Auto"):
        asyncio.run(coordinator.async_set_zone_options(1, {"StTem": 3}))

    assert coordinator.client.async_get_status.await_args.args[0] == 0
    coordinator.client.async_set_options.assert_not_awaited()
    assert coordinator.zone_snapshot(0) is None
