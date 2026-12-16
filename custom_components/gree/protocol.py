"""Async client for the Gree ducted UDP protocol."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

from .const import (
    GCM_AAD,
    GCM_IV,
    GENERIC_ECB_KEY,
    GENERIC_GCM_KEY,
    MASTER_MODES_BY_CODE,
    MASTER_REQUIRED_COLUMNS,
    MAX_PROPERTY_NAME_LENGTH,
    MAX_STATUS_BYTES,
    MAX_STATUS_COLUMNS,
    POLL_GAP_SECONDS,
    QUERY_REQUEST_TIMEOUT,
    ZONE_REQUIRED_COLUMNS,
)
from .exceptions import (
    GreeCommunicationError,
    GreeEncryptionError,
    GreeError,
    GreeProtocolError,
    GreeResponseAlignmentError,
    GreeTimeoutError,
)


# RmType indexes the English preset list for the zone protocol generation.
# The Wi-Fi firmware version and InProtocol are independent of these fields.
ROOM_VERSION_COLUMNS = ("IntProVer", "MainConProVer", "SubConProVer")
ROOM_NAME_COLUMNS = ("RmType", "RmNum", *ROOM_VERSION_COLUMNS, "VavleAllOn")
ROOM_PRESETS_V1 = (
    "Zone", "Host", "Guest", "Bedroom", "Dining", "Baby", "Study",
    "Coffee", "Hovel", "Playroom", "Kitchen", "Bath", "Hall", "Other",
)
ROOM_PRESETS_V2 = (
    "Zone", "Living", "Lounge", "Dining", "Kitchen", "Family", "Office",
    "Master Bedroom", "Bedroom", "Nursery", "Guest", "Media", "Gym", "Games",
    "Other",
)


def open_zone_id(values: Mapping[str, Any]) -> int | None:
    """Only single-digit room designations are understood in plugin 5001."""
    zone = values.get("VavleAllOn")
    return zone if type(zone) is int and 1 <= zone <= 9 else None


def room_name(zone_id: int, values: Mapping[str, Any]) -> str | None:
    """Suggest a panel label without treating a missing preset as type zero."""
    preset = values.get("RmType")
    if type(preset) is not int or preset < 0:
        return None
    if preset == 0:
        return f"Zone_{zone_id}"

    # GREE+ treats omitted version fields on older modules as zero.
    versions = [values.get(key, 0) for key in ROOM_VERSION_COLUMNS]
    if any(type(v) is int and v >= 2 for v in versions):
        names = ROOM_PRESETS_V2
    elif all(type(v) is int and v in (0, 1) for v in versions):
        names = ROOM_PRESETS_V1
    else:
        return None
    number = values.get("RmNum")
    if preset >= len(names) or type(number) is not int or not 0 <= number < 8:
        return None
    return f"{names[preset]}_{number + 1}"


def master_mode(values: Mapping[str, Any]) -> str | None:
    """Decode master power and mode independently of the UI's mode order."""
    if values.get("Pow") == 0:
        return "off"
    mode = values.get("Mod")
    if values.get("Pow") == 1 and type(mode) is int:
        return MASTER_MODES_BY_CODE.get(mode)
    return None


def wifi_firmware_version(hid: object) -> str | None:
    """Extract only the module image version. The separate ver field differs."""
    if not isinstance(hid, str):
        return None
    match = re.fullmatch(r"[0-9]{12}\+U-W05SAV([0-9]{1,3}\.[0-9]{1,3})\.bin", hid)
    return match[1] if match else None


class _OneShotDatagramProtocol(asyncio.DatagramProtocol):
    """Send one datagram and resolve a future with the first reply."""

    def __init__(self, payload: bytes, future: asyncio.Future[bytes]) -> None:
        self._payload = payload
        self._future = future

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        transport.sendto(self._payload)  # type: ignore[attr-defined]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if not self._future.done():
            self._future.set_result(data)

    def error_received(self, exc: Exception) -> None:
        if not self._future.done():
            self._future.set_exception(exc)

    def connection_lost(self, exc: Exception | None) -> None:
        if exc is not None and not self._future.done():
            self._future.set_exception(exc)


class GreeDuctedClient:
    """Communicate with one physical Gree ducted controller."""

    def __init__(
        self,
        host: str,
        port: int,
        mac: str,
        *,
        timeout: float,
        encryption_version: int = 1,
        encryption_key: str | None = None,
        uid: int = 0,
    ) -> None:
        self.host = host
        self.port = port
        self.mac = mac.replace(":", "").replace("-", "").lower()
        self.timeout = timeout
        self.encryption_version = encryption_version
        self.uid = uid
        self._user_provided_key = bool(encryption_key)
        self._key = encryption_key.encode("utf-8") if encryption_key else None

        if encryption_version not in (1, 2):
            raise GreeProtocolError(
                f"Unsupported encryption version {encryption_version}"
            )
        if self._key is not None and len(self._key) != 16:
            raise GreeEncryptionError("Configured encryption key must be 16 bytes")

    @property
    def is_bound(self) -> bool:
        """Return whether a device-specific key is available."""
        return self._key is not None

    def clear_learned_key(self) -> bool:
        """Discard a learned session key, preserving any explicitly set key."""
        if self._user_provided_key or self._key is None:
            return False
        self._key = None
        return True

    async def async_ensure_bound(self) -> None:
        """Obtain the device-specific key when it was not configured."""
        if self._key is not None:
            return

        generic_key = (
            GENERIC_ECB_KEY if self.encryption_version == 1 else GENERIC_GCM_KEY
        )
        bind = {"mac": self.mac, "t": "bind", "uid": 0}
        if self.encryption_version == 2:
            bind["cid"] = self.mac
        inner = await self._async_request(bind, key=generic_key, packet_index=1)

        if (
            inner.get("t") not in (None, "bindok", "bindOk")
            or inner.get("r", 200) != 200
        ):
            raise GreeProtocolError(
                "Controller rejected the bind request "
                f"(type={inner.get('t')!r}, code={inner.get('r')!r})"
            )
        key = inner.get("key")
        if not isinstance(key, str) or len(key.encode("utf-8")) != 16:
            raise GreeProtocolError("Bind response did not contain a valid key")
        self._key = key.encode("utf-8")

    async def async_get_status(
        self, zone_id: int, requested_columns: Sequence[str]
    ) -> dict[str, Any]:
        """Fetch and safely align status values for a zone."""
        batches = self._status_batches(zone_id, requested_columns)
        await self.async_ensure_bound()
        values: dict[str, Any] = {}
        for columns in batches:
            inner = await self._async_request(self._status_request(zone_id, columns))
            if inner.get("r", 200) != 200:
                raise GreeProtocolError(
                    f"Status request returned response code {inner.get('r')}"
                )
            values.update(self.align_status_response(inner, columns))
        return values

    @classmethod
    async def async_discover_mac(
        cls, host: str, port: int, *, timeout: float, encryption_version: int
    ) -> str:
        """Read the base MAC from a directed Gree discovery response."""
        client = cls(host, port, "", timeout=timeout, encryption_version=encryption_version)
        try:
            packet = json.loads(await client._async_exchange(b'{"t":"scan"}'))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise GreeProtocolError("Controller returned invalid discovery data") from err
        if not isinstance(packet, dict):
            raise GreeProtocolError("Controller returned invalid discovery data")
        if packet.get("t") == "pack":
            key = GENERIC_ECB_KEY if encryption_version == 1 else GENERIC_GCM_KEY
            packet = client._decode_outer(packet, key)
        mac = packet.get("mac")
        if packet.get("t") != "dev" or not isinstance(mac, str):
            raise GreeProtocolError("Discovery did not identify a Gree controller")
        return mac

    async def async_discover_rooms(self) -> list[int]:
        """Read room IDs from this controller's legacy sub-device list."""
        await self.async_ensure_bound()
        reply = await self._async_request(
            {"cid": self.mac, "i": 0, "mac": self.mac, "t": "subDev"}
        )
        devices = reply.get("list")
        owner = reply.get("mac", self.mac)
        if (
            reply.get("t") != "subList"
            or reply.get("r", 200) != 200
            or not isinstance(devices, list)
            or not isinstance(owner, str)
            or owner.lower() != self.mac
        ):
            raise GreeProtocolError("Invalid controller sub-device list")

        rooms: set[int] = set()
        for device in devices:
            if not isinstance(device, dict) or device.get("mid", "5001") not in ("5001", 5001):
                continue
            mac = device.get("mac")
            if (
                not isinstance(mac, str)
                or not re.fullmatch(r"[0-9a-fA-F]{12}[0-9]{2}", mac)
                or mac[:-2].lower() != self.mac
            ):
                continue
            zone_id = int(mac[-2:])
            if zone_id != 0:  # 00 is the master.
                rooms.add(zone_id)
        return sorted(rooms)

    async def async_discover_room_names(
        self, master_id: int = 0
    ) -> tuple[dict[int, str | None], set[int]]:
        """Keep every discovered room even if optional naming reads fail."""
        try:
            room_ids = await self.async_discover_rooms()
        except GreeError:
            # Status and sub-device discovery are independent capabilities.
            master = await self.async_get_status(master_id, ["Pow", "VavleAllOn"])
            if zone := open_zone_id(master):
                return {}, {zone}
            raise
        rooms: dict[int, str | None] = dict.fromkeys(room_ids)
        designations: set[int] = set()
        # Bound the extra time spent holding the controller lock during setup.
        try:
            async with asyncio.timeout(5):
                try:
                    master = await self.async_get_status(master_id, ["Pow", "VavleAllOn"])
                except GreeError:
                    pass
                else:
                    if zone := open_zone_id(master):
                        designations.add(zone)
                for zone_id in rooms:
                    await asyncio.sleep(POLL_GAP_SECONDS)
                    try:
                        values = await self.async_get_status(zone_id, ROOM_NAME_COLUMNS)
                    except GreeError:
                        continue
                    if zone := open_zone_id(values):
                        designations.add(zone)
                    rooms[zone_id] = room_name(zone_id, values)
        except TimeoutError:
            pass
        return rooms, designations

    async def async_read_open_zone_name(self, zone_id: int) -> str | None:
        """A passive outlet may answer status without appearing in subList."""
        try:
            async with asyncio.timeout(QUERY_REQUEST_TIMEOUT):
                values = await self.async_get_status(zone_id, ROOM_NAME_COLUMNS)
        except (GreeError, TimeoutError):
            return None
        if "VavleAllOn" in values and open_zone_id(values) != zone_id:
            return None
        return room_name(zone_id, values)

    async def async_validate_zone(self, zone_id: int, *, master: bool) -> None:
        """Check that a controller or room provides the expected status fields."""
        required = MASTER_REQUIRED_COLUMNS if master else ZONE_REQUIRED_COLUMNS
        values = await self.async_get_status(zone_id, sorted(required))
        self.require_columns(values, required)
        if any(type(values[field]) is not int for field in required):
            raise GreeProtocolError("Controller returned invalid zone status values")

    def _status_request(self, zone_id: int, columns: Sequence[str]) -> dict[str, Any]:
        return {
            "r": 200,
            "cols": list(columns),
            "mac": self._zone_mac(zone_id),
            "t": "status",
        }

    def _status_batches(self, zone_id: int, columns: Sequence[str]) -> list[list[str]]:
        """Split status reads by both column count and serialized byte size."""
        if not columns or len(set(columns)) != len(columns):
            raise GreeProtocolError("Status properties must be nonempty and unique")
        batches: list[list[str]] = []
        current: list[str] = []
        for column in columns:
            if (
                not isinstance(column, str)
                or len(column) > MAX_PROPERTY_NAME_LENGTH
                or re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", column) is None
            ):
                raise GreeProtocolError("Invalid status property name")
            candidate = current + [column]
            size = len(
                json.dumps(
                    self._status_request(zone_id, candidate), separators=(",", ":")
                ).encode("utf-8")
            )
            if len(candidate) > MAX_STATUS_COLUMNS or size > MAX_STATUS_BYTES:
                single_size = len(
                    json.dumps(
                        self._status_request(zone_id, [column]), separators=(",", ":")
                    ).encode("utf-8")
                )
                if single_size > MAX_STATUS_BYTES:
                    raise GreeProtocolError(
                        "Single status property exceeds request size limit"
                    )
                if current:
                    batches.append(current)
                current = [column]
            else:
                current = candidate
        if current:
            batches.append(current)
        return batches

    async def async_set_options(
        self,
        zone_id: int,
        options: Mapping[str, int | float],
    ) -> None:
        """Set a validated collection of options for a zone."""
        await self.async_ensure_bound()
        names = list(options)
        values = [options[name] for name in names]
        inner = await self._async_request(
            {
                "opt": names,
                "p": values,
                "t": "cmd",
                "sub": self._zone_mac(zone_id),
            }
        )
        if inner.get("r", 200) != 200:
            raise GreeProtocolError(f"Command returned response code {inner.get('r')}")

    @staticmethod
    def align_status_response(
        response: Mapping[str, Any], requested_columns: Sequence[str]
    ) -> dict[str, Any]:
        """Map response values to columns without making unsafe assumptions."""
        values = response.get("dat")
        if not isinstance(values, list):
            raise GreeProtocolError("Status response does not contain a data list")

        returned_columns = response.get("cols")
        if returned_columns is not None:
            if not isinstance(returned_columns, list) or not all(
                isinstance(column, str) for column in returned_columns
            ):
                raise GreeResponseAlignmentError(
                    "Status response columns are malformed"
                )
            if len(returned_columns) != len(values):
                raise GreeResponseAlignmentError(
                    "Returned column and value counts do not match"
                )
            if len(set(returned_columns)) != len(returned_columns):
                raise GreeResponseAlignmentError(
                    "Status response contains duplicate columns"
                )
            unexpected = set(returned_columns) - set(requested_columns)
            if unexpected:
                raise GreeResponseAlignmentError(
                    f"Status response contains unexpected columns: {sorted(unexpected)}"
                )
            return dict(zip(returned_columns, values, strict=True))

        if len(values) != len(requested_columns):
            raise GreeResponseAlignmentError(
                "Controller omitted returned columns and the value count differs "
                "from the request"
            )
        return dict(zip(requested_columns, values, strict=True))

    @staticmethod
    def require_columns(values: Mapping[str, Any], required: Collection[str]) -> None:
        """Require fields needed to represent or control an entity."""
        missing = set(required) - set(values)
        if missing:
            raise GreeProtocolError(
                f"Status response is missing required columns: {sorted(missing)}"
            )

    async def _async_request(
        self,
        inner: Mapping[str, Any],
        *,
        key: bytes | None = None,
        packet_index: int = 0,
    ) -> dict[str, Any]:
        encryption_key = key or self._key
        if encryption_key is None:
            raise GreeEncryptionError("Device has not been bound")

        plaintext = json.dumps(inner, separators=(",", ":"))
        outer = self._encode_outer(plaintext, encryption_key, packet_index)
        response_bytes = await self._async_exchange(
            json.dumps(outer, separators=(",", ":")).encode("utf-8")
        )
        try:
            response = json.loads(response_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise GreeProtocolError("Controller returned invalid outer JSON") from err
        if not isinstance(response, dict):
            raise GreeProtocolError("Controller outer response is not an object")
        return self._decode_outer(response, encryption_key)

    async def _async_exchange(self, payload: bytes) -> bytes:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bytes] = loop.create_future()
        transport: asyncio.DatagramTransport | None = None
        try:
            transport, _ = await loop.create_datagram_endpoint(
                lambda: _OneShotDatagramProtocol(payload, future),
                remote_addr=(self.host, self.port),
            )
            async with asyncio.timeout(self.timeout):
                return await future
        except TimeoutError as err:
            raise GreeTimeoutError(
                f"Timed out waiting for {self.host}:{self.port}"
            ) from err
        except OSError as err:
            raise GreeCommunicationError(
                f"UDP communication with {self.host}:{self.port} failed"
            ) from err
        finally:
            if transport is not None:
                transport.close()

    def _encode_outer(
        self, plaintext: str, key: bytes, packet_index: int
    ) -> dict[str, Any]:
        outer: dict[str, Any] = {
            "cid": "app",
            "i": packet_index,
            "t": "pack",
            "tcid": self.mac,
            "uid": self.uid,
        }
        try:
            if self.encryption_version == 1:
                cipher = AES.new(key, AES.MODE_ECB)
                encrypted = cipher.encrypt(
                    pad(plaintext.encode("utf-8"), AES.block_size)
                )
                outer["pack"] = base64.b64encode(encrypted).decode("ascii")
            else:
                cipher = AES.new(key, AES.MODE_GCM, nonce=GCM_IV)
                cipher.update(GCM_AAD)
                encrypted, tag = cipher.encrypt_and_digest(plaintext.encode("utf-8"))
                outer["pack"] = base64.b64encode(encrypted).decode("ascii")
                outer["tag"] = base64.b64encode(tag).decode("ascii")
        except (TypeError, ValueError) as err:
            raise GreeEncryptionError("Unable to encrypt request") from err
        return outer

    def _decode_outer(self, response: Mapping[str, Any], key: bytes) -> dict[str, Any]:
        encoded_pack = response.get("pack")
        if not isinstance(encoded_pack, str):
            raise GreeProtocolError("Controller response does not contain a pack")
        try:
            encrypted = base64.b64decode(encoded_pack, validate=True)
            if self.encryption_version == 1:
                cipher = AES.new(key, AES.MODE_ECB)
                plaintext = unpad(cipher.decrypt(encrypted), AES.block_size)
            else:
                encoded_tag = response.get("tag")
                if not isinstance(encoded_tag, str):
                    raise GreeProtocolError("GCM response does not contain a tag")
                tag = base64.b64decode(encoded_tag, validate=True)
                cipher = AES.new(key, AES.MODE_GCM, nonce=GCM_IV)
                cipher.update(GCM_AAD)
                plaintext = cipher.decrypt_and_verify(encrypted, tag)
            decoded = json.loads(plaintext.decode("utf-8"))
        except GreeProtocolError:
            raise
        except (
            binascii.Error,
            UnicodeDecodeError,
            ValueError,
            json.JSONDecodeError,
        ) as err:
            raise GreeEncryptionError("Unable to decrypt controller response") from err
        if not isinstance(decoded, dict):
            raise GreeProtocolError("Decrypted response is not an object")
        return decoded

    def _zone_mac(self, zone_id: int) -> str:
        return f"{self.mac}{zone_id:02d}"
