"""Master fan eligibility is checked against fresh and proposed settings."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from gree_hass_import import load_protocol_modules

protocol, exceptions = load_protocol_modules()
COOL = {"Pow": 1, "Mod": 1, "WdSpd": 1, "Quier": 1}
TURBO = {"WdSpd": 6, "Quier": 0}
QUIET = {"WdSpd": 1, "Quier": 1}


@pytest.fixture
def coordinator(runtime_modules):
    module, _, _ = runtime_modules
    client = protocol.GreeDuctedClient("127.0.0.1", 7000, "001122334455", timeout=1)
    client.async_get_status = AsyncMock()
    client.async_set_options = AsyncMock()
    coordinator = module.GreeDuctedCoordinator(SimpleNamespace(), client)
    coordinator.register_zone(module.ZoneConfig(0, True, 3))
    coordinator.data = {0: module.ZoneSnapshot(COOL)}
    return coordinator


@pytest.mark.parametrize(
    ("power", "mode", "extra"),
    [
        (0, 1, {}),
        (0, 2, {"Pow": 1}),
        (1, 99, {}),
        (1, 1, {"Pow": 0}),
        (1, 4, {"Pow": 0}),
        (1, 5, {"Pow": 0}),
    ],
)
def test_invalid_turbo_publishes_fresh_state_without_writing(
    coordinator, power, mode, extra
):
    current = {**COOL, "Pow": power, "Mod": mode}
    coordinator.client.async_get_status.return_value = current

    with pytest.raises(exceptions.GreeProtocolError, match="Turbo"):
        asyncio.run(coordinator.async_set_zone_options(0, {"WdSpd": 6, **extra}))

    coordinator.client.async_get_status.assert_awaited_once()
    coordinator.client.async_set_options.assert_not_awaited()
    assert coordinator.zone_snapshot(0).values == current


@pytest.mark.parametrize("mode", [0, 1, 2, 4, 5])
def test_turbo_clears_quiet_and_verifies_once(coordinator, mode):
    current = {**COOL, "Mod": mode}
    applied = {**current, **TURBO}
    coordinator.client.async_get_status.side_effect = [current, applied]

    asyncio.run(coordinator.async_set_zone_options(0, TURBO))

    coordinator.client.async_set_options.assert_awaited_once_with(0, applied)
    assert coordinator.client.async_get_status.await_count == 2
    assert coordinator.zone_snapshot(0).values == applied


def test_ignored_turbo_is_verified_without_replay(coordinator, runtime_modules, monkeypatch):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "COMMAND_VERIFY_DELAY_SECONDS", 0)
    actual = {**COOL, "Quier": 0}
    coordinator.client.async_get_status.side_effect = [COOL, actual, actual]

    with pytest.raises(exceptions.GreeCommandVerificationError, match="fan speed"):
        asyncio.run(coordinator.async_set_zone_options(0, TURBO))

    coordinator.client.async_set_options.assert_awaited_once_with(0, {**COOL, **TURBO})
    assert coordinator.client.async_get_status.await_count == 3
    assert coordinator.zone_snapshot(0).values == actual


@pytest.mark.parametrize(
    ("current", "changes"),
    [
        ({**COOL, **TURBO}, {"Pow": 0}),
        ({**COOL, **TURBO}, {"Mod": 4}),
        ({**COOL, **TURBO}, {"Mod": 3}),
        (COOL, {"Mod": 4}),
        (COOL, {"Pow": 0}),
        ({**COOL, "Mod": 4}, {"WdSpd": 3, "Quier": 0}),
        ({**COOL, "Pow": 0}, {"WdSpd": 5, "Quier": 0}),
    ],
)
def test_retained_fan_settings_and_ordinary_speeds(coordinator, current, changes):
    command = {**current, **changes}
    # On a power or mode change, the controller may reset the retained speed.
    actual = command if "WdSpd" in changes else {**command, "WdSpd": 1}
    coordinator.client.async_get_status.side_effect = [current, actual]

    asyncio.run(coordinator.async_set_zone_options(0, changes))

    coordinator.client.async_set_options.assert_awaited_once_with(0, command)
    assert coordinator.zone_snapshot(0).values == actual


@pytest.mark.parametrize("mode", [0, 1, 2, 5])
def test_quiet_in_active_auto_cool_and_heat(coordinator, mode):
    current = {**COOL, "Mod": mode, "WdSpd": 3, "Quier": 0}
    applied = {**current, **QUIET}
    coordinator.client.async_get_status.side_effect = [current, applied]

    asyncio.run(coordinator.async_set_zone_options(0, QUIET))

    coordinator.client.async_set_options.assert_awaited_once_with(0, applied)
    assert coordinator.zone_snapshot(0).values == applied


@pytest.mark.parametrize(
    ("power", "mode", "extra"),
    [
        (0, 1, {}),
        (0, 2, {"Pow": 1}),
        (1, 4, {}),
        (1, 4, {"Mod": 5}),
        (1, 99, {}),
        (1, 5, {"Pow": 0}),
        (1, 1, {"Mod": 4}),
    ],
)
def test_quiet_requires_both_current_and_proposed_mode(coordinator, power, mode, extra):
    current = {**COOL, "Pow": power, "Mod": mode, "Quier": 0}
    coordinator.client.async_get_status.return_value = current

    with pytest.raises(exceptions.GreeProtocolError, match="Quiet"):
        asyncio.run(coordinator.async_set_zone_options(0, {"Quier": 1, **extra}))

    coordinator.client.async_set_options.assert_not_awaited()
    assert coordinator.zone_snapshot(0).values == current


@pytest.mark.parametrize(("flag", "reason"), [("OMod", "Holiday"), ("Demand", "I-Demand")])
@pytest.mark.parametrize("changes", [{"WdSpd": 3}, {"Quier": 0}, QUIET, TURBO])
def test_special_modes_block_explicit_fan_changes_under_lock(
    coordinator, flag, reason, changes
):
    current = {**COOL, "Mod": 2, flag: 1, "InProtocol": 21}

    async def read_status(zone, columns):
        assert coordinator._request_lock.locked()
        return current

    coordinator.client.async_get_status.side_effect = read_status
    with pytest.raises(exceptions.GreeProtocolError, match=reason):
        asyncio.run(coordinator.async_set_zone_options(0, changes))

    coordinator.client.async_get_status.assert_awaited_once()
    coordinator.client.async_set_options.assert_not_awaited()
    assert coordinator.zone_snapshot(0).values == current


@pytest.mark.parametrize("flag", ["OMod", "Demand"])
@pytest.mark.parametrize("changes", [{"Pow": 0}, {"Mod": 4}])
def test_special_modes_do_not_block_power_or_mode(coordinator, flag, changes):
    current = {**COOL, "Mod": 2, flag: 1}
    applied = {**current, **changes, flag: 0, "Quier": 0}
    coordinator.client.async_get_status.side_effect = [current, applied]

    asyncio.run(coordinator.async_set_zone_options(0, changes))

    coordinator.client.async_set_options.assert_awaited_once_with(
        0, {**COOL, "Mod": 2, **changes}
    )
    assert coordinator.zone_snapshot(0).values == applied
