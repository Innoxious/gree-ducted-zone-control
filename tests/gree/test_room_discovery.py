"""Legacy room discovery uses a bound, read-only request and local zone IDs."""

import asyncio
from unittest.mock import AsyncMock, call

import pytest
from gree_hass_import import load_protocol_modules

protocol, exceptions = load_protocol_modules()
MAC = "aabbcc001122"


def client_with_reply(reply):
    client = protocol.GreeDuctedClient("localhost", 7000, MAC, timeout=1)
    client._async_request = AsyncMock(
        side_effect=[{"t": "bindOk", "key": "test fixture key"}, reply]
    )
    return client


def test_discovery_binds_once_and_returns_only_unique_owned_rooms():
    devices = [
        {"mac": MAC + "00", "mid": "5000"},
        {"mac": MAC + "00"},
        {"mac": MAC + "99", "mid": 5001},
        {"mac": MAC.upper() + "07", "mid": "5001", "name": "zone"},
        {"mac": MAC + "07"},
        {"mac": MAC + "01"},
        {"mac": MAC + "03", "mid": "5000"},
        {"mac": MAC + "04", "mid": "unrelated"},
        {"mac": "00112233445502"},
        {"mac": MAC + "5"},
        {"mac": MAC + "006"},
        {"mac": MAC + "1a"},
        {"mac": MAC + "+1"},
        {"mac": MAC + "０８"},
        {"mac": 42},
        {},
        None,
    ]
    client = client_with_reply({"t": "subList", "c": len(devices), "list": devices})
    assert asyncio.run(client.async_discover_rooms()) == [1, 7, 99]
    assert client.is_bound
    assert client._async_request.await_args_list == [
        call(
            {"mac": MAC, "t": "bind", "uid": 0},
            key=protocol.GENERIC_ECB_KEY,
            packet_index=1,
        ),
        call({"cid": MAC, "i": 0, "mac": MAC, "t": "subDev"}),
    ]


@pytest.mark.parametrize(
    "fields",
    [
        {"t": "dat"},
        {"r": 500},
        {"mac": "001122334455"},
        {"mac": None},
        {"list": None},
        {"list": {"mac": MAC + "01"}},
    ],
)
def test_rejects_invalid_discovery_reply(fields):
    client = client_with_reply({"t": "subList", "list": [{"mac": MAC + "01"}], **fields})
    with pytest.raises(exceptions.GreeProtocolError):
        asyncio.run(client.async_discover_rooms())


@pytest.mark.parametrize("devices", [[], [{"mac": MAC + "00"}], [{"mac": "00112233445501"}]])
def test_no_room_candidates(devices):
    client = client_with_reply({"t": "subList", "list": devices})
    assert asyncio.run(client.async_discover_rooms()) == []


@pytest.mark.parametrize(
    ("preset", "number", "expected"),
    [(2, 0, "Lounge_1"), (3, 0, "Dining_1"), (6, 0, "Office_1"),
     (6, 1, "Office_2"), (99, 0, None), (6, -1, None), (6, 8, None),
     (6, True, None), (6, None, None), ("2", 0, None), ([], 0, None)],
)
def test_room_preset_labels(preset, number, expected):
    assert protocol.room_name({"RmType": preset, "RmNum": number}) == expected


def test_optional_name_reads_preserve_room_selection(monkeypatch):
    client = client_with_reply({})
    client.async_discover_rooms = AsyncMock(return_value=[1, 2, 3])
    client.async_get_status = AsyncMock(
        side_effect=[exceptions.GreeTimeoutError(), {}, {"RmType": 6, "RmNum": 2}]
    )
    monkeypatch.setattr(protocol, "POLL_GAP_SECONDS", 0)
    assert asyncio.run(client.async_discover_room_names()) == {1: None, 2: None, 3: "Office_3"}
    client.async_get_status.assert_has_awaits(
        [call(zone, ["RmType", "RmNum"]) for zone in (1, 2, 3)]
    )
