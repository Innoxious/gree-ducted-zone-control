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
    assert protocol.room_name(4, {"RmType": preset, "RmNum": number, "IntProVer": 2}) == expected


def test_optional_name_reads_preserve_room_selection(monkeypatch):
    client = client_with_reply({})
    client.async_discover_rooms = AsyncMock(return_value=[1, 2, 3])
    client.async_get_status = AsyncMock(
        side_effect=[{"VavleAllOn": 7}, exceptions.GreeTimeoutError(), {}, {"RmType": 6, "RmNum": 2, "SubConProVer": 2}]
    )
    monkeypatch.setattr(protocol, "POLL_GAP_SECONDS", 0)
    assert asyncio.run(client.async_discover_room_names()) == (
        {1: None, 2: None, 3: "Office_3"}, {7}
    )
    client.async_get_status.assert_has_awaits(
        [call(0, ["Pow", "VavleAllOn"]), *[call(zone, protocol.ROOM_NAME_COLUMNS) for zone in (1, 2, 3)]]
    )


@pytest.mark.parametrize(
    "revision,labels",
    [
        (1, "Zone|Host|Guest|Bedroom|Dining|Baby|Study|Coffee|Hovel|Playroom|Kitchen|Bath|Hall|Other"),
        (2, "Zone|Living|Lounge|Dining|Kitchen|Family|Office|Master Bedroom|Bedroom|Nursery|Guest|Media|Gym|Games|Other"),
    ],
)
def test_all_room_presets(revision, labels):
    for code, label in enumerate(labels.split("|")):
        values = {"RmType": code, "RmNum": 7, "IntProVer": revision}
        assert protocol.room_name(3, values) == f"{label}_{8 if code else 3}"


@pytest.mark.parametrize("key", ["IntProVer", "MainConProVer", "SubConProVer"])
@pytest.mark.parametrize("version", [2, 3])
def test_any_new_protocol_selects_second_table(key, version):
    values = {"RmType": 7, "RmNum": 0, "IntProVer": 1, "MainConProVer": 0, "SubConProVer": 1}
    values[key] = version
    assert protocol.room_name(4, values) == "Master Bedroom_1"


def test_legacy_unknown_and_generic_room_names():
    assert protocol.room_name(8, {"RmType": 0}) == "Zone_8"
    assert protocol.room_name(2, {"RmType": 6, "RmNum": 0}) == "Study_1"
    assert protocol.room_name(2, {"RmType": 14, "RmNum": 1}) is None
    assert protocol.room_name(2, {"RmType": -1, "RmNum": 0}) is None
    assert protocol.room_name(2, {"RmType": False, "RmNum": 0}) is None
    assert protocol.room_name(2, {"RmNum": 0}) is None
    for bad in (False, "2", -1, None, []):
        assert protocol.room_name(1, {"RmType": 3, "RmNum": 0, "IntProVer": bad}) is None


def test_designation_survives_unsupported_subdevice_discovery():
    client = client_with_reply({})
    client.async_discover_rooms = AsyncMock(side_effect=exceptions.GreeTimeoutError())
    client.async_get_status = AsyncMock(return_value={"Pow": 1, "VavleAllOn": 6})
    assert asyncio.run(client.async_discover_room_names()) == ({}, {6})


def test_conflicting_designations_are_preserved_for_manual_review(monkeypatch):
    client = client_with_reply({})
    client.async_discover_rooms = AsyncMock(return_value=[1])
    client.async_get_status = AsyncMock(side_effect=[{"VavleAllOn": 6}, {"VavleAllOn": 1}])
    monkeypatch.setattr(protocol, "POLL_GAP_SECONDS", 0)
    assert asyncio.run(client.async_discover_room_names()) == ({1: None}, {1, 6})


@pytest.mark.parametrize(
    "reply,expected",
    [
        ({"VavleAllOn": 7, "RmType": 4, "RmNum": 0, "IntProVer": 2}, "Kitchen_1"),
        ({"VavleAllOn": 2, "RmType": 4, "RmNum": 0, "IntProVer": 2}, None),
        ({"VavleAllOn": 7}, None),
        (exceptions.GreeTimeoutError(), None),
    ],
)
def test_passive_zone_name_uses_only_designated_address(reply, expected):
    client = client_with_reply({})
    client.async_get_status = AsyncMock(side_effect=[reply])
    assert asyncio.run(client.async_read_open_zone_name(7)) == expected
    client.async_get_status.assert_awaited_once_with(7, protocol.ROOM_NAME_COLUMNS)
    client._async_request.assert_not_awaited()
