"""Requested settings must match readback without replaying controller writes."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from gree_hass_import import load_protocol_modules

protocol, exceptions = load_protocol_modules()

BASELINE = {"Pow": 1, "Mod": 4, "WdSpd": 3, "Quier": 0, "StTem": 4}


def make_coordinator(module):
    client = protocol.GreeDuctedClient(
        "127.0.0.1", 7000, "001122334455", timeout=1
    )
    coordinator = module.GreeDuctedCoordinator(SimpleNamespace(), client)
    coordinator.register_zone(module.ZoneConfig(0, True, 3))
    coordinator.register_zone(module.ZoneConfig(1, False, 3))
    client.async_set_options = AsyncMock()
    return coordinator


def record_publications(coordinator):
    publications = []

    def publish(data):
        coordinator.data = data
        publications.append(data)

    coordinator.async_set_updated_data = publish
    return publications


@pytest.mark.parametrize(
    ("zone", "changes", "readback"),
    [
        (0, {"WdSpd": 1}, {**BASELINE, "WdSpd": 1, "Demand": 7}),
        (0, {"Mod": 5, "Quier": 0}, {**BASELINE, "Mod": 5}),
        (1, {"StTem": 0}, {**BASELINE, "StTem": 0}),
        # Power-off can alter operating fields; only explicit requests matter.
        (0, {"Pow": 0}, {**BASELINE, "Pow": 0, "Mod": 1, "WdSpd": 0}),
        (1, {"Pow": 0}, {**BASELINE, "Pow": 0, "StTem": 0}),
    ],
)
def test_immediate_match_publishes_actual_state_without_delay(
    runtime_modules, monkeypatch, zone, changes, readback
):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    publications = record_publications(coordinator)
    master_check = [BASELINE] if "StTem" in changes else []
    coordinator.client.async_get_status = AsyncMock(
        side_effect=[*master_check, BASELINE, readback]
    )
    sleep = AsyncMock()
    monkeypatch.setattr(module.asyncio, "sleep", sleep)

    asyncio.run(coordinator.async_set_zone_options(zone, changes))

    sleep.assert_not_awaited()
    command_fields = ("Pow", "Mod", "WdSpd", "Quier") if zone == 0 else changes
    expected = {field: changes.get(field, BASELINE[field]) for field in command_fields}
    coordinator.client.async_set_options.assert_awaited_once_with(zone, expected)
    assert coordinator.client.async_get_status.await_count == 2 + len(master_check)
    assert len(publications) == 1 + len(master_check)
    assert coordinator.zone_snapshot(zone).values == readback
    assert coordinator.zone_snapshot(zone).last_success is not None


def test_delayed_settle_succeeds_and_publishes_both_actual_reads(
    runtime_modules, monkeypatch
):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    publications = record_publications(coordinator)
    settled = {**BASELINE, "WdSpd": 1, "Demand": 9}
    coordinator.client.async_get_status = AsyncMock(
        side_effect=[BASELINE, BASELINE, settled]
    )
    sleep = AsyncMock()
    monkeypatch.setattr(module.asyncio, "sleep", sleep)

    asyncio.run(coordinator.async_set_zone_options(0, {"WdSpd": 1}))

    sleep.assert_awaited_once_with(module.COMMAND_VERIFY_DELAY_SECONDS)
    assert [data[0].values for data in publications] == [BASELINE, settled]
    assert coordinator.client.async_set_options.await_count == 1
    assert coordinator.client.async_get_status.await_count == 3


@pytest.mark.parametrize("zone,changes", [(0, {"WdSpd": 1}), (1, {"StTem": 0})])
def test_persistent_mismatch_raises_and_preserves_controller_state(
    runtime_modules, monkeypatch, zone, changes
):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    publications = record_publications(coordinator)
    final = {**BASELINE, "Demand": 8}
    master_check = [BASELINE] if "StTem" in changes else []
    coordinator.client.async_get_status = AsyncMock(
        side_effect=[*master_check, BASELINE, BASELINE, final]
    )
    sleep = AsyncMock()
    monkeypatch.setattr(module.asyncio, "sleep", sleep)

    with pytest.raises(exceptions.GreeCommandVerificationError) as caught:
        asyncio.run(coordinator.async_set_zone_options(zone, changes))

    assert isinstance(caught.value, exceptions.GreeError)
    expected_label = "fan speed" if zone == 0 else "target temperature"
    assert expected_label in str(caught.value)
    assert "001122334455" not in str(caught.value)
    sleep.assert_awaited_once_with(module.COMMAND_VERIFY_DELAY_SECONDS)
    assert [data[zone].values for data in publications if zone in data] == [BASELINE, final]
    assert coordinator.zone_snapshot(zone).values == final
    assert coordinator.zone_available(zone)
    assert coordinator.client.async_set_options.await_count == 1


def test_delayed_read_failure_keeps_immediate_snapshot(
    runtime_modules, monkeypatch
):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "POLL_GAP_SECONDS", 0)
    coordinator = make_coordinator(module)
    publications = record_publications(coordinator)
    immediate = {**BASELINE, "Demand": 2}
    coordinator.client.async_get_status = AsyncMock(
        side_effect=[
            BASELINE,
            immediate,
            exceptions.GreeTimeoutError("delayed read failed"),
            exceptions.GreeTimeoutError("delayed read failed again"),
        ]
    )
    monkeypatch.setattr(module.asyncio, "sleep", AsyncMock())

    with pytest.raises(exceptions.GreeTimeoutError):
        asyncio.run(coordinator.async_set_zone_options(0, {"WdSpd": 1}))

    assert len(publications) == 1
    assert coordinator.zone_snapshot(0).values == immediate
    assert coordinator.client.async_set_options.await_count == 1
    assert coordinator.client.async_get_status.await_count == 4
    assert not coordinator._request_lock.locked()


def test_read_retries_do_not_replay_command(runtime_modules, monkeypatch):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "POLL_GAP_SECONDS", 0)
    coordinator = make_coordinator(module)
    settled = {**BASELINE, "WdSpd": 1}
    coordinator.client.async_get_status = AsyncMock(
        side_effect=[
            BASELINE,
            exceptions.GreeTimeoutError("immediate transient failure"),
            BASELINE,
            exceptions.GreeTimeoutError("delayed transient failure"),
            settled,
        ]
    )
    monkeypatch.setattr(module.asyncio, "sleep", AsyncMock())

    asyncio.run(coordinator.async_set_zone_options(0, {"WdSpd": 1}))

    assert coordinator.client.async_set_options.await_count == 1
    assert coordinator.client.async_get_status.await_count == 5
    assert coordinator.zone_snapshot(0).values == settled


@pytest.mark.parametrize(
    "zone,changes",
    [
        (0, {"StTem": 2}),
        (1, {"Mod": 4}),
        (1, {"WdSpd": 1}),
        (0, {"Unknown": 1}),
        (0, {}),
    ],
)
def test_invalid_command_fields_rejected_before_write(runtime_modules, zone, changes):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    coordinator.client.async_get_status = AsyncMock(return_value=BASELINE)

    with pytest.raises((exceptions.GreeProtocolError, ValueError)):
        asyncio.run(coordinator.async_set_zone_options(zone, changes))

    coordinator.client.async_set_options.assert_not_awaited()
    assert coordinator.data == {}


def test_partial_command_match_reports_only_unapplied_setting(
    runtime_modules, monkeypatch
):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    other_zone = module.ZoneSnapshot({"Pow": 0, "StTem": 3}, consecutive_failures=1)
    coordinator.data = {1: other_zone}
    cool = {**BASELINE, "Mod": 1}
    partial = {**cool, "WdSpd": 1}
    coordinator.client.async_get_status = AsyncMock(
        side_effect=[cool, partial, partial]
    )
    monkeypatch.setattr(module.asyncio, "sleep", AsyncMock())

    with pytest.raises(exceptions.GreeCommandVerificationError) as caught:
        asyncio.run(coordinator.async_set_zone_options(0, {"WdSpd": 1, "Quier": 1}))

    assert "quiet mode" in str(caught.value)
    assert "fan speed" not in str(caught.value)
    assert coordinator.zone_snapshot(0).values == partial
    assert coordinator.zone_snapshot(1) is other_zone
    assert coordinator.client.async_set_options.await_count == 1


def test_lock_held_across_settle_delay_and_readback(runtime_modules, monkeypatch):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    settled = {**BASELINE, "WdSpd": 1}
    order = []
    coordinator.client.async_get_status = AsyncMock(
        side_effect=[BASELINE, BASELINE, settled]
    )

    async def run():
        delay_entered, finish_delay = asyncio.Event(), asyncio.Event()

        async def delay(seconds):
            assert seconds == module.COMMAND_VERIFY_DELAY_SECONDS
            assert coordinator._request_lock.locked()
            order.append("delay")
            delay_entered.set()
            await finish_delay.wait()

        monkeypatch.setattr(module.asyncio, "sleep", delay)

        async def competitor():
            async with coordinator._request_lock:
                assert coordinator.zone_snapshot(0).values == settled
                order.append("other transaction")

        command = asyncio.create_task(coordinator.async_set_zone_options(0, {"WdSpd": 1}))
        await delay_entered.wait()
        competing = asyncio.create_task(competitor())
        assert coordinator.zone_snapshot(0).values == BASELINE
        assert not competing.done()
        finish_delay.set()
        await asyncio.gather(command, competing)
        assert order == ["delay", "other transaction"]
        assert not coordinator._request_lock.locked()

    asyncio.run(run())


def test_cancelled_verification_releases_lock_without_replaying_write(
    runtime_modules, monkeypatch
):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    coordinator.client.async_get_status = AsyncMock(side_effect=[BASELINE, BASELINE])

    async def run():
        delay_entered = asyncio.Event()

        async def delay(seconds):
            delay_entered.set()
            await asyncio.Event().wait()

        monkeypatch.setattr(module.asyncio, "sleep", delay)
        command = asyncio.create_task(coordinator.async_set_zone_options(0, {"WdSpd": 1}))
        await delay_entered.wait()
        command.cancel()
        with pytest.raises(asyncio.CancelledError):
            await command
        assert not coordinator._request_lock.locked()
        assert coordinator.zone_snapshot(0).values == BASELINE

    asyncio.run(run())
    assert coordinator.client.async_set_options.await_count == 1


@pytest.mark.parametrize(
    ("power", "mode", "changes"),
    [
        (1, 3, {"WdSpd": 1}),
        (1, 3, {"Quier": 1}),
        (1, 3, {"WdSpd": 6, "Quier": 0}),
        (1, 3, {"Mod": 4, "WdSpd": 1}),
        (1, 4, {"Mod": 3, "Quier": 0}),
        (0, 3, {"Pow": 1, "WdSpd": 1}),
    ],
)
def test_dry_blocks_explicit_fan_changes_before_write(runtime_modules, power, mode, changes):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    coordinator._publish_zone_readback(0, BASELINE)
    current = {**BASELINE, "Pow": power, "Mod": mode}
    coordinator.client.async_get_status = AsyncMock(return_value=current)

    with pytest.raises(exceptions.GreeProtocolError, match="Dry"):
        asyncio.run(coordinator.async_set_zone_options(0, changes))

    coordinator.client.async_set_options.assert_not_awaited()
    assert coordinator.zone_snapshot(0).values == current


def test_dry_allows_room_setpoint_power_and_off_preselection(runtime_modules):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    dry = {**BASELINE, "Mod": 3}
    off = {**dry, "Pow": 0}
    coordinator.client.async_get_status = AsyncMock(side_effect=[
        BASELINE, dry, dry, BASELINE, {**BASELINE, "StTem": 5}, dry, off,
        off, {**off, "WdSpd": 1},
    ])

    async def run():
        await coordinator.async_set_zone_options(0, {"Mod": 3})
        await coordinator.async_set_zone_options(1, {"StTem": 5})
        await coordinator.async_set_zone_options(0, {"Pow": 0})
        await coordinator.async_set_zone_options(0, {"WdSpd": 1, "Quier": 0})

    asyncio.run(run())
    assert coordinator.client.async_set_options.await_count == 4
    coordinator.client.async_set_options.assert_awaited_with(
        0, {"Pow": 0, "Mod": 3, "WdSpd": 1, "Quier": 0}
    )
