"""Read-only Wi-Fi module firmware metadata."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from gree_hass_import import load_protocol_modules

protocol, exceptions = load_protocol_modules()
HID = "000000000000+U-W05SAV1.27.bin"


@pytest.mark.parametrize(
    ("hid", "expected"),
    [
        (HID, "1.27"),
        ("000000000000+U-W05SAV1.08.bin", "1.08"),
        ("V1.2.1", None),
        ("000000000000+U-W05SAV1.27.bin private", None),
        ("000000000000+U-W05SAV1.27xbin", None),
        ("000000000000+U-W05SAV1.123456789012.bin", None),
        ("000000000000+unknownV1.27.bin", None),
        (None, None),
        ([], None),
        (123, None),
    ],
)
def test_only_recognized_image_versions_are_exposed(hid, expected):
    assert protocol.wifi_firmware_version(hid) == expected


def make_coordinator(module):
    client = protocol.GreeDuctedClient(
        "127.0.0.1", 7000, "001122334455", timeout=1, encryption_key="test fixture key"
    )
    coordinator = module.GreeDuctedCoordinator(SimpleNamespace(), client)
    coordinator.register_zone(module.ZoneConfig(7, True, 3))
    return coordinator


def test_firmware_separate_from_normal_status(runtime_modules):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    client = coordinator.client
    requests = []

    async def request(inner):
        assert coordinator._request_lock.locked()
        assert inner["t"] == "status"
        assert inner["mac"] == client.mac + "07"
        requests.append(inner["cols"])
        if inner["cols"] == ["hid"]:
            return {"cols": ["hid"], "dat": [HID]}
        return {"cols": ["Pow", "Mod", "WdSpd", "Quier"], "dat": [0, 4, 1, 0]}

    client._async_request = request

    async def run():
        assert await coordinator.async_read_firmware_version(7) == "1.27"
        assert not coordinator.data
        for _ in range(2):
            coordinator.data = await coordinator._async_update_data()
            assert coordinator.zone_available(7)
            assert "hid" not in coordinator.zone_snapshot(7).values

    asyncio.run(run())
    assert requests[0] == ["hid"]
    assert all("hid" not in columns for columns in requests[1:])


@pytest.mark.parametrize(
    "reply",
    [
        {"cols": [], "dat": []},
        {"cols": ["hid"], "dat": [None]},
        {"cols": ["ver"], "dat": ["V1.2.1"]},
        {"cols": ["hid"], "dat": []},
        exceptions.GreeTimeoutError("private details"),
        exceptions.GreeEncryptionError("private details"),
    ],
)
def test_optional_failure_is_isolated(runtime_modules, caplog, reply):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    coordinator._controller_failure_polls = 2
    coordinator.data = {7: module.ZoneSnapshot({"Pow": 1}, consecutive_failures=1)}
    original = coordinator.data
    request = coordinator.client._async_request = AsyncMock(side_effect=[reply])

    assert asyncio.run(coordinator.async_read_firmware_version(7)) is None
    request.assert_awaited_once()
    assert coordinator.data is original
    assert coordinator._controller_failure_polls == 2
    assert coordinator.zone_available(7)
    assert not caplog.records


def test_firmware_deadline_includes_wait_for_controller(runtime_modules, monkeypatch):
    module, _, _ = runtime_modules
    coordinator = make_coordinator(module)
    monkeypatch.setattr(module, "QUERY_REQUEST_TIMEOUT", 0)
    coordinator.client.async_get_status = AsyncMock()

    async def run():
        async with coordinator._request_lock:
            assert await coordinator.async_read_firmware_version(7) is None

    asyncio.run(run())
    coordinator.client.async_get_status.assert_not_awaited()
