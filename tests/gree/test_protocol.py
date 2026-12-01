"""Tests for the Gree ducted protocol parser and crypto envelope."""

from __future__ import annotations

import asyncio
import base64
import json
from unittest.mock import AsyncMock

import pytest
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from gree_hass_import import load_protocol_modules

protocol, exceptions = load_protocol_modules()
GreeDuctedClient = protocol.GreeDuctedClient
GreeEncryptionError = exceptions.GreeEncryptionError
GreeProtocolError = exceptions.GreeProtocolError
GreeResponseAlignmentError = exceptions.GreeResponseAlignmentError


def test_aligns_using_returned_columns() -> None:
    result = GreeDuctedClient.align_status_response(
        {"cols": ["StTem", "Pow"], "dat": [4, 1]},
        ["Pow", "StTem", "TemSen"],
    )
    assert result == {"StTem": 4, "Pow": 1}


def test_aligns_without_columns_only_when_lengths_match() -> None:
    result = GreeDuctedClient.align_status_response({"dat": [1, 4]}, ["Pow", "StTem"])
    assert result == {"Pow": 1, "StTem": 4}


@pytest.mark.parametrize(
    "response",
    [
        {"cols": ["Pow"], "dat": [1, 2]},
        {"cols": ["Pow", "Pow"], "dat": [1, 1]},
        {"cols": ["Unknown"], "dat": [1]},
        {"dat": [1]},
    ],
)
def test_rejects_unsafe_alignment(response: dict[str, object]) -> None:
    with pytest.raises(GreeResponseAlignmentError):
        GreeDuctedClient.align_status_response(response, ["Pow", "StTem"])


def test_rejects_non_list_data() -> None:
    with pytest.raises(GreeProtocolError):
        GreeDuctedClient.align_status_response({"dat": None}, ["Pow"])


def test_requires_entity_fields() -> None:
    with pytest.raises(GreeProtocolError, match="StTem"):
        GreeDuctedClient.require_columns({"Pow": 1}, {"Pow", "StTem"})


def test_decodes_valid_v1_response() -> None:
    key = b"1234567890abcdef"
    client = GreeDuctedClient("127.0.0.1", 7000, "001122334455", timeout=1)
    inner = {"t": "dat", "cols": ["Pow"], "dat": [1], "r": 200}
    cipher = AES.new(key, AES.MODE_ECB)
    encrypted = cipher.encrypt(
        pad(json.dumps(inner, separators=(",", ":")).encode(), AES.block_size)
    )
    decoded = client._decode_outer({"pack": base64.b64encode(encrypted).decode()}, key)
    assert decoded == inner


def test_rejects_invalid_encrypted_response() -> None:
    client = GreeDuctedClient("127.0.0.1", 7000, "001122334455", timeout=1)
    with pytest.raises(GreeEncryptionError):
        client._decode_outer({"pack": "not-base64!"}, b"1234567890abcdef")


def test_accepts_controller_bindok_capitalization() -> None:
    client = GreeDuctedClient("127.0.0.1", 7000, "001122334455", timeout=1)
    client._async_request = AsyncMock(
        return_value={
            "t": "bindOk",
            "r": 200,
            "key": "1234567890abcdef",
        }
    )
    asyncio.run(client.async_ensure_bound())
    assert client.is_bound


@pytest.mark.parametrize(
    "props",
    [
        ["Property" + str(i) for i in range(50)],
        ["LongProperty" + "A" * 45 + str(i) for i in range(20)],
    ],
)
def test_status_splits_by_count_and_bytes_and_aligns_each_reply(props):
    client = GreeDuctedClient(
        "127.0.0.1", 7000, "001122334455", timeout=1, encryption_key="1234567890abcdef"
    )
    requests = []

    async def request(inner, **kwargs):
        requests.append(inner)
        assert len(inner["cols"]) <= 22
        assert len(json.dumps(inner, separators=(",", ":")).encode()) <= 512
        # Return a subset in a different order, including a legitimate zero.
        returned = list(reversed(inner["cols"][::2]))
        return {"cols": returned, "dat": [0] * len(returned)}

    client._async_request = request
    result = asyncio.run(client.async_get_status(0, props))
    assert len(requests) > 1
    assert [p for r in requests for p in r["cols"]] == props
    assert result == {p: 0 for r in requests for p in r["cols"][::2]}
    assert all(r["t"] == "status" for r in requests)


def test_normal_poll_remains_one_request():
    from staged_gree.const import DUCTED_STATUS_COLUMNS

    client = GreeDuctedClient("127.0.0.1", 7000, "001122334455", timeout=1)
    assert client._status_batches(0, DUCTED_STATUS_COLUMNS) == [
        list(DUCTED_STATUS_COLUMNS)
    ]


@pytest.mark.parametrize("configured", [True, False])
def test_clear_key_preserves_explicit_keys(configured):
    client = GreeDuctedClient(
        "127.0.0.1",
        7000,
        "001122334455",
        timeout=1,
        encryption_key="1234567890abcdef" if configured else None,
    )
    client._key = b"1234567890abcdef"
    assert client.clear_learned_key() is not configured
    assert client.is_bound is configured
