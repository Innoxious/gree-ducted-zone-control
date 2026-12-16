"""Exercise routine polling and readback at the inner UDP request boundary."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from gree_hass_import import load_protocol_modules

protocol, _ = load_protocol_modules()


@pytest.fixture
def coordinator(runtime_modules, monkeypatch):
    module, _, _ = runtime_modules
    monkeypatch.setattr(module, "POLL_GAP_SECONDS", 0)
    client = protocol.GreeDuctedClient(
        "127.0.0.1", 7000, "001122334455", timeout=1, encryption_key="1234567890abcdef"
    )
    coordinator = module.GreeDuctedCoordinator(object(), client)
    for zone in (9, 0, 2):
        coordinator.register_zone(module.ZoneConfig(zone, zone == 0, 1))
    return coordinator


def test_one_small_request_per_configured_address(coordinator, runtime_modules):
    module, _, _ = runtime_modules
    assert module.POLL_INTERVAL == timedelta(seconds=30)
    states = {
        0: {"Pow": 0, "Mod": 2, "WdSpd": 3, "Quier": 0, "TemUnit": 1},
        2: {"Pow": 1, "Mod": 2, "StTem": 0, "StFahFlg": 1, "TemUnit": 1},
        9: {"Pow": 0, "Mod": 2, "StTem": 4, "StFahFlg": 0, "TemUnit": 1},
    }
    requests = []

    async def request(inner):
        assert coordinator._request_lock.locked()
        assert inner["t"] == "status"
        requests.append(inner["mac"])
        state = states[int(inner["mac"][-2:])]
        expected = state.keys() | {"VavleAllOn"}
        if inner["mac"].endswith("00"):
            expected.update({
                "EnSvSt", "HeatSvStTemMax", "CoolSvStTemMin", "CSvStTemMinFlg",
                "HSvStTemMaxFlg", "AllErr", "OMod", "LowDeHumi", "Demand", "InProtocol",
            })
        assert set(inner["cols"]) == expected
        columns = list(reversed(state))
        return {"cols": columns, "dat": [state[name] for name in columns]}

    coordinator.client._async_request = request
    asyncio.run(coordinator._async_interval_refresh(None))
    assert requests == [f"{coordinator.client.mac}{zone:02d}" for zone in (0, 2, 9)]
    assert {
        zone: snapshot.values for zone, snapshot in coordinator.data.items()
    } == states


def test_missing_optional_fields_do_not_mask_a_failed_room(coordinator):
    request = coordinator.client._async_request = AsyncMock(
        side_effect=[
            {"cols": ["Pow", "Mod", "WdSpd", "Quier"], "dat": [1, 2, 3, 0]},
            {"cols": ["Pow", "StTem", "StFahFlg", "TemUnit"], "dat": [1, 4, 1, 1]},
            {"cols": ["Pow", "StTem"], "dat": [0, 3]},
            {"cols": ["Pow", "Mod", "WdSpd", "Quier"], "dat": [0, 2, 3, 0]},
            {"cols": ["StTem", "Pow"], "dat": [0, 1]},
            {"cols": ["Pow"], "dat": [1]},
        ]
    )

    async def run():
        await coordinator._async_interval_refresh(None)
        previous = coordinator.zone_snapshot(9)
        await coordinator._async_interval_refresh(None)
        assert coordinator.zone_available(0)
        assert coordinator.zone_available(2)
        assert coordinator.zone_snapshot(2).values == {"Pow": 1, "StTem": 0}
        assert not coordinator.zone_available(9)
        failed = coordinator.zone_snapshot(9)
        assert failed.values == previous.values == {"Pow": 0, "StTem": 3}
        assert failed.last_success == previous.last_success
        assert failed.consecutive_failures == 1

    asyncio.run(run())
    assert request.await_count == 6


def test_room_command_reads_precision_from_the_same_room(coordinator):
    columns = ["Pow", "StTem", "StFahFlg", "TemUnit", "Mod"]
    request = coordinator.client._async_request = AsyncMock(
        side_effect=[
            {"cols": columns, "dat": [1, 3, 1, 0, 2]},
            {"r": 200},
            {"cols": columns, "dat": [0, 3, 1, 0, 2]},
        ]
    )
    asyncio.run(coordinator.async_set_zone_options(2, {"Pow": 0}))
    before, command, after = [call.args[0] for call in request.await_args_list]
    assert before == after
    assert before["t"] == "status"
    assert set(before["cols"]) == set(columns) | {"VavleAllOn"}
    assert command["t"] == "cmd"
    assert command["sub"] == before["mac"] == f"{coordinator.client.mac}02"
    assert coordinator.zone_snapshot(2).values["StFahFlg"] == 1
    assert coordinator.data.keys() == {2}
