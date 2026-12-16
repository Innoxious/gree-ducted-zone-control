"""Always-open protection applies to panel designations and manually marked rooms."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from gree_hass_import import load_protocol_modules

protocol, exceptions = load_protocol_modules()

ROOM = {"Pow": 1, "StTem": 4}
MASTER = {"Pow": 1, "Mod": 4, "WdSpd": 1, "Quier": 0}


@pytest.fixture
def coordinator(runtime_modules):
    module, _, _ = runtime_modules
    client = protocol.GreeDuctedClient("127.0.0.1", 7000, "001122334455", timeout=1)
    client.async_get_status = AsyncMock()
    client.async_set_options = AsyncMock()
    coordinator = module.GreeDuctedCoordinator(SimpleNamespace(), client)
    coordinator.register_zone(module.ZoneConfig(0, True, 3, always_open=True))
    coordinator.register_zone(module.ZoneConfig(1, False, 3))
    coordinator.register_zone(module.ZoneConfig(2, False, 3, always_open=True))
    return coordinator


@pytest.mark.parametrize("changes", [{"Pow": 0}, {"Pow": 0, "StTem": 3}])
def test_explicit_close_rejected_before_io(coordinator, changes):
    with pytest.raises(exceptions.GreeProtocolError, match="always-open"):
        asyncio.run(coordinator.async_set_zone_options(2, changes))

    coordinator.client.async_get_status.assert_not_awaited()
    coordinator.client.async_set_options.assert_not_awaited()


@pytest.mark.parametrize("power", [0, None, "0"])
def test_setpoint_cannot_echo_off_or_unknown_power(coordinator, power):
    coordinator._publish_zone_readback(2, ROOM)
    current = {**ROOM, "Pow": power}
    coordinator.client.async_get_status.side_effect = [MASTER, current]

    with pytest.raises(exceptions.GreeProtocolError, match="Always-open"):
        asyncio.run(coordinator.async_set_zone_options(2, {"StTem": 3}))

    coordinator.client.async_set_options.assert_not_awaited()
    assert coordinator.zone_snapshot(2).values == current


def test_protected_room_setpoint_uses_single_verified_write(
    coordinator, runtime_modules, monkeypatch
):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "COMMAND_VERIFY_DELAY_SECONDS", 0)
    settled = {**ROOM, "StTem": 3}
    coordinator.client.async_get_status.side_effect = [MASTER, ROOM, ROOM, settled]

    asyncio.run(coordinator.async_set_zone_options(2, {"StTem": 3}))

    coordinator.client.async_set_options.assert_awaited_once_with(2, {"StTem": 3})
    assert coordinator.zone_snapshot(2).values == settled


@pytest.mark.parametrize(
    ("zone_id", "current"),
    [
        (0, {"Pow": 1, "Mod": 4, "WdSpd": 1, "Quier": 0}),
        (1, {**ROOM, "VavleAllOn": 7, "RmType": 1, "RmNum": 0}),
    ],
)
def test_master_and_unmarked_first_room_can_turn_off(coordinator, zone_id, current):
    off = {**current, "Pow": 0}
    coordinator.client.async_get_status.side_effect = [current, off]

    asyncio.run(coordinator.async_set_zone_options(zone_id, {"Pow": 0}))

    assert coordinator.client.async_set_options.await_args.args[1]["Pow"] == 0
    assert coordinator.zone_snapshot(zone_id).values == off


def test_old_coordinator_cannot_close_room_after_reconfiguration(coordinator):
    async def run():
        await coordinator.async_stop()
        with pytest.raises(exceptions.GreeCommunicationError, match="reloaded"):
            await coordinator.async_set_zone_options(1, {"Pow": 0})

    asyncio.run(run())
    coordinator.client.async_get_status.assert_not_awaited()
    coordinator.client.async_set_options.assert_not_awaited()


def test_reload_during_pre_write_read_cancels_pending_close(coordinator):
    async def run():
        reading = asyncio.Event()
        finish_read = asyncio.Event()

        async def read(*args):
            reading.set()
            await finish_read.wait()
            return ROOM

        coordinator.client.async_get_status.side_effect = read
        command = asyncio.create_task(coordinator.async_set_zone_options(1, {"Pow": 0}))
        await reading.wait()
        finish_read.set()
        await coordinator.async_stop()
        with pytest.raises(exceptions.GreeCommunicationError, match="reloaded"):
            await command

    asyncio.run(run())
    coordinator.client.async_set_options.assert_not_awaited()


@pytest.mark.parametrize("raw", [None, 0, -1, 10, 11, 255, True, "1", 1.0, []])
def test_ambiguous_designations_are_not_room_ids(raw):
    assert protocol.open_zone_id({"VavleAllOn": raw}) is None


def test_new_designation_blocks_close_during_command(coordinator):
    coordinator.client.async_get_status.return_value = {**ROOM, "VavleAllOn": 1}
    with pytest.raises(exceptions.GreeProtocolError, match="always-open"):
        asyncio.run(coordinator.async_set_zone_options(1, {"Pow": 0}))
    assert coordinator.open_zone == 1
    coordinator.client.async_set_options.assert_not_awaited()


def test_designation_changes_and_conflicts(coordinator, runtime_modules, monkeypatch):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "POLL_GAP_SECONDS", 0)
    client = coordinator.client
    client.async_ensure_bound = AsyncMock()
    client.async_discover_rooms = AsyncMock(return_value=[1, 2])
    client.async_read_open_zone_name = AsyncMock(side_effect=["Hall_1", "Kitchen_1", None])

    async def poll(*zones):
        client.async_get_status.side_effect = [
            {**values, "VavleAllOn": zone}
            for values, zone in zip((MASTER, ROOM, ROOM), zones, strict=True)
        ]
        await coordinator._async_interval_refresh(None)

    async def run():
        await poll(7, 7, 7)
        assert coordinator.open_zone == 7
        assert coordinator.open_zone_name == "Hall_1"
        assert coordinator.discovered_rooms == {1, 2}
        assert set(coordinator.data) == {0, 1, 2}
        assert not coordinator.zone_always_open(1)
        await poll(1, 1, 1)
        assert coordinator.open_zone_name == "Kitchen_1"
        assert coordinator.zone_always_open(1)
        assert coordinator.zone_always_open(2)
        assert not coordinator.zone_always_open(0)
        await poll(None, None, None)
        assert coordinator.open_zone_name is None
        assert coordinator.open_zone is None
        assert coordinator.zone_always_open(1)
        await poll(7, 1, 7)
        assert coordinator.open_zone is None
        assert coordinator.zone_always_open(1)
        await poll(7, 7, 7)
        assert not coordinator.zone_always_open(1)
        assert coordinator.zone_always_open(2)

    asyncio.run(run())
    client.async_discover_rooms.assert_awaited_once()
    client.async_set_options.assert_not_awaited()
