"""Shared polling coordinator for a Gree ducted controller."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_start
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    COMMAND_VERIFY_DELAY_SECONDS,
    DEFAULT_MAX_ONLINE_ATTEMPTS,
    MASTER_MODE_CODES,
    MASTER_REQUIRED_COLUMNS,
    MASTER_STATUS_COLUMNS,
    MAX_QUERY_FAILURES,
    MAX_QUERY_PROPERTIES,
    POLL_GAP_SECONDS,
    POLL_INTERVAL,
    POLL_RETRIES,
    QUERY_REQUEST_TIMEOUT,
    QUERY_TOTAL_TIMEOUT,
    STALE_KEY_FAILURE_POLLS,
    TURBO_SPEED,
    ZONE_REQUIRED_COLUMNS,
    ZONE_STATUS_COLUMNS,
)
from .energy import (
    COOL_MIN,
    ENERGY_FIELDS,
    HEAT_MAX,
    EnergySettings,
    decode_energy,
    encode_energy_limit,
)
from .exceptions import (
    GreeCommandVerificationError,
    GreeCommunicationError,
    GreeEncryptionError,
    GreeError,
    GreeProtocolError,
    GreeTimeoutError,
)
from .protocol import GreeDuctedClient, master_mode, open_zone_id, wifi_firmware_version
from .room_targets import room_targets
from .temperature import decode_setpoint, encode_setpoint, is_bit

_LOGGER = logging.getLogger(__name__)


def fan_change_error(
    values: Mapping[str, Any], *, turbo: bool = False, quiet: bool = False
) -> str | None:
    """Check an explicit fan selection against one master snapshot."""
    if values.get("OMod") == 1:
        return "Fan speed cannot be changed during Holiday"
    if values.get("Demand") == 1:
        return "Fan speed cannot be changed during I-Demand"
    if values.get("Pow") and values.get("Mod") == MASTER_MODE_CODES["dry"]:
        return "Fan speed cannot be changed in Dry mode"
    mode = master_mode(values) if type(values.get("Pow")) is int else None
    if turbo and mode not in ("auto", "cool", "heat", "fan_only"):
        return "Turbo requires active Auto, Cool, Heat or Fan Only mode"
    if quiet and mode not in ("auto", "cool", "heat"):
        return "Quiet requires active Auto, Cool or Heat mode"
    return None


@dataclass(frozen=True, slots=True)
class ZoneConfig:
    """Configuration required to poll and control a zone."""

    zone_id: int
    master: bool
    max_failures: int
    always_open: bool = False


@dataclass(frozen=True, slots=True)
class ZoneSnapshot:
    """Latest validated state and communication health for one zone."""

    values: dict[str, Any]
    last_success: datetime | None = None
    consecutive_failures: int = 0
    last_error: str | None = None


class GreeDuctedCoordinator(DataUpdateCoordinator[dict[int, ZoneSnapshot]]):
    """Poll all zones through one serialized controller connection."""

    def __init__(self, hass: HomeAssistant, client: GreeDuctedClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="Gree ducted",
            update_interval=None,
            always_update=True,
        )
        self.client = client
        self.data = {}
        self._zones: dict[int, ZoneConfig] = {}
        self._request_lock = asyncio.Lock()
        self._unsub_start = None
        self._initial_refresh = None
        self._refresh_task = None
        self._unsub_interval = None
        self._controller_failure_polls = 0
        self._refresh_running = False
        self._stopped = False
        self.discovered_rooms: set[int] | None = None
        self._discovery_attempted = False
        self._named_zone: int | None = None
        self._panel_name: str | None = None
        self._name_refresh_at = 0.0
        self._protected_zones: set[int] = set()

    def start(self) -> None:
        """Start one explicit polling timer for this controller."""
        if self._unsub_start is None and self._unsub_interval is None:
            self._unsub_start = async_at_start(self.hass, self._start_interval)

    @callback
    def _start_interval(self, hass: HomeAssistant) -> None:
        """Attach the interval after Home Assistant reaches its running state."""
        self._unsub_start = None
        if self._stopped:
            return
        self._unsub_interval = async_track_time_interval(
            hass,
            self._async_interval_refresh,
            POLL_INTERVAL,
            name="Gree ducted",
            cancel_on_shutdown=True,
        )
        self._initial_refresh = hass.async_create_task(
            self._async_interval_refresh(dt_util.utcnow()),
            "Initial Gree ducted refresh",
        )

    async def async_stop(self) -> None:
        """Cancel scheduled and in-flight polls before the controller is reloaded."""
        self._stopped = True
        if self._unsub_start is not None:
            self._unsub_start()
            self._unsub_start = None
        if self._unsub_interval is not None:
            self._unsub_interval()
            self._unsub_interval = None
        tasks = {self._initial_refresh, self._refresh_task} - {None}
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        async with self._request_lock:
            self._initial_refresh = None

    def _check_running(self) -> None:
        if self._stopped:
            raise GreeCommunicationError("Controller is being reloaded")

    async def _async_interval_refresh(self, now: datetime) -> None:
        """Refresh all zones on the shared interval."""
        if self._stopped or self._refresh_running:
            return
        self._refresh_running = True
        self._refresh_task = asyncio.current_task()
        try:
            self.async_set_updated_data(await self._async_update_data())
        finally:
            self._refresh_task = None
            self._refresh_running = False

    async def async_read_firmware_version(self, master_zone_id: int) -> str | None:
        """Read optional module metadata once at setup, outside zone polling."""
        try:
            async with asyncio.timeout(QUERY_REQUEST_TIMEOUT), self._request_lock:
                self._check_running()
                values = await self.client.async_get_status(master_zone_id, ["hid"])
        except (GreeError, TimeoutError):
            return None
        return wifi_firmware_version(values.get("hid"))

    @property
    def open_zone_name(self) -> str | None:
        """Never attach a cached panel name to a different outlet."""
        return self._panel_name if self.open_zone == self._named_zone else None

    async def async_validate_room(self, zone_id: int) -> None:
        """Check a proposed room using the active controller's request lock."""
        async with self._request_lock:
            self._check_running()
            await self.client.async_validate_zone(zone_id, master=False)

    def register_zone(self, config: ZoneConfig) -> None:
        """Register a configured zone with this controller."""
        existing = self._zones.get(config.zone_id)
        if existing is not None and existing != config:
            raise ValueError(
                f"Zone {config.zone_id} has conflicting controller configuration"
            )
        self._zones[config.zone_id] = config

    def zone_snapshot(self, zone_id: int) -> ZoneSnapshot | None:
        """Return the latest snapshot for a zone."""
        return self.data.get(zone_id)

    def _master_config(self) -> ZoneConfig | None:
        """Find the master, including nonzero master IDs in YAML."""
        return next((zone for zone in self._zones.values() if zone.master), None)

    @property
    def master_values(self) -> Mapping[str, Any]:
        """Use the latest published master state for room controls."""
        master = self._master_config()
        snapshot = self.zone_snapshot(master.zone_id) if master else None
        return snapshot.values if snapshot else {}

    @property
    def master_in_auto(self) -> bool:
        return master_mode(self.master_values) == "auto"

    @property
    def open_zone(self) -> int | None:
        """Report a designation only when the available readings agree."""
        zones = {
            zone for snapshot in self.data.values()
            if not snapshot.consecutive_failures and (zone := open_zone_id(snapshot.values))
        }
        return next(iter(zones)) if len(zones) == 1 else None

    def zone_always_open(self, zone_id: int) -> bool:
        """Manual protection is additive and never applies to the master."""
        config = self._zones[zone_id]
        return not config.master and (config.always_open or zone_id in self._protected_zones)

    def zone_available(self, zone_id: int) -> bool:
        """Return availability using validated data and per-zone failures."""
        snapshot = self.zone_snapshot(zone_id)
        config = self._zones.get(zone_id)
        return bool(
            snapshot is not None
            and snapshot.values
            and config is not None
            and snapshot.consecutive_failures < config.max_failures
        )

    async def _async_update_data(self) -> dict[int, ZoneSnapshot]:
        """Fetch all configured zones sequentially."""
        async with self._request_lock:
            updated = dict(self.data)
            zone_configs = [self._zones[zone] for zone in sorted(self._zones)]

            try:
                await self._async_bind_with_retry()
            except GreeError as err:
                _LOGGER.warning("Unable to bind to Gree controller: %s", type(err).__name__)
                return {
                    config.zone_id: self._failed_snapshot(config.zone_id, err)
                    for config in zone_configs
                }

            all_recoverable_failures = bool(zone_configs)
            for index, config in enumerate(zone_configs):
                try:
                    values = await self._async_poll_zone_with_retry(config)
                except GreeError as err:
                    if not isinstance(
                        err, (GreeCommunicationError, GreeEncryptionError)
                    ):
                        all_recoverable_failures = False
                    updated[config.zone_id] = self._failed_snapshot(config.zone_id, err)
                    _LOGGER.warning(
                        "Gree zone %s status failed: %s", config.zone_id, err
                    )
                else:
                    all_recoverable_failures = False
                    updated[config.zone_id] = ZoneSnapshot(
                        values=values,
                        last_success=dt_util.utcnow(),
                    )

                if index < len(zone_configs) - 1:
                    await asyncio.sleep(POLL_GAP_SECONDS)

            # Keep protection through missing fields or a partial poll. A complete
            # poll with a new designation can retire the previous one.
            zones = {
                zone for snapshot in updated.values()
                if (zone := open_zone_id(snapshot.values))
            }
            if zones and not any(snapshot.consecutive_failures for snapshot in updated.values()):
                self._protected_zones = zones
            if zones and not self._discovery_attempted:
                self._discovery_attempted = True
                try:
                    async with asyncio.timeout(QUERY_REQUEST_TIMEOUT):
                        self.discovered_rooms = set(await self.client.async_discover_rooms())
                except (GreeError, TimeoutError):
                    pass
            if len(zones) == 1:
                zone = next(iter(zones))
                now = asyncio.get_running_loop().time()
                if self._named_zone != zone or now >= self._name_refresh_at:
                    self._panel_name = await self.client.async_read_open_zone_name(zone)
                    self._named_zone = zone
                    # Pick up panel renames without querying a passive outlet every poll.
                    self._name_refresh_at = now + (600 if self._panel_name else 120)
            self._record_controller_poll(all_recoverable_failures)
            return updated

    def _record_controller_poll(self, all_recoverable_failures: bool) -> None:
        """Recover only when every zone failed to communicate or decrypt."""
        if not all_recoverable_failures:
            self._controller_failure_polls = 0
            return
        self._controller_failure_polls += 1
        if self._controller_failure_polls < STALE_KEY_FAILURE_POLLS:
            return
        self._controller_failure_polls = 0
        if self.client.clear_learned_key():
            _LOGGER.warning(
                "All Gree zones failed repeatedly; re-binding on the next poll"
            )
        else:
            _LOGGER.warning(
                "All Gree zones failed repeatedly; configured encryption key preserved"
            )

    async def async_query_properties(
        self, zone_id: int, columns: list[str]
    ) -> dict[str, Any]:
        """Read selected properties without publishing or changing HVAC state."""
        if zone_id not in self._zones:
            raise ValueError("Zone is not configured")
        # Validate all names before any traffic, including the action's limit.
        self.client._status_batches(zone_id, columns)
        if len(columns) > MAX_QUERY_PROPERTIES:
            raise ValueError("Too many diagnostic properties")
        states: dict[str, Any] = {}
        missing: list[str] = []
        errors: dict[str, str] = {}
        attempted = 0
        failures = 0
        try:
            async with asyncio.timeout(QUERY_TOTAL_TIMEOUT):
                for column in columns:
                    # Release the shared lock between reads so normal control and
                    # polling can proceed. Diagnostics never retry commands.
                    async with self._request_lock:
                        self._check_running()
                        attempted += 1
                        try:
                            async with asyncio.timeout(QUERY_REQUEST_TIMEOUT):
                                requested = (
                                    ["Pow"] if column == "Pow" else ["Pow", column]
                                )
                                values = await self.client.async_get_status(
                                    zone_id, requested
                                )
                                self.client.require_columns(values, {"Pow"})
                        except (GreeError, TimeoutError) as err:
                            errors[column] = (
                                GreeTimeoutError.__name__
                                if isinstance(err, TimeoutError)
                                else type(err).__name__
                            )
                            failures += 1
                        else:
                            failures = 0
                            if column in values:
                                states[column] = values[column]
                            else:
                                missing.append(column)
                    if failures >= MAX_QUERY_FAILURES:
                        break
                    if attempted < len(columns):
                        await asyncio.sleep(POLL_GAP_SECONDS)
        except TimeoutError:
            # The overall deadline can expire in a read or while waiting for the
            # lock. Distinguish failed/unfinished reads from unattempted names.
            if (
                attempted
                and columns[attempted - 1] not in states
                and columns[attempted - 1] not in missing
                and columns[attempted - 1] not in errors
            ):
                errors[columns[attempted - 1]] = GreeTimeoutError.__name__
        return {
            "zone_id": zone_id,
            "states": states,
            "missing": missing,
            "errors": errors,
            "skipped": columns[attempted:],
        }

    async def _async_bind_with_retry(self) -> None:
        """Bind to the controller, retrying transient communication failures."""
        for attempt in range(POLL_RETRIES + 1):
            try:
                await self.client.async_ensure_bound()
                return
            except GreeCommunicationError:
                if attempt >= POLL_RETRIES:
                    raise
                await asyncio.sleep(POLL_GAP_SECONDS)
        raise AssertionError("Unreachable bind retry state")

    async def _async_check_room_target(self) -> Mapping[str, Any]:
        """Check the actual master mode under the command lock before a setpoint."""
        master = self._master_config()
        # Room-only YAML has no master entity. Read the controller's master
        # address without adding a zone to polling or publishing a phantom entity.
        if master is None and 0 in self._zones:
            raise GreeProtocolError("Cannot identify the master for this room")
        config = master or ZoneConfig(0, True, DEFAULT_MAX_ONLINE_ATTEMPTS)
        values = await self._async_poll_zone_with_retry(config)
        mode = master_mode(values)
        if mode is None:
            raise GreeProtocolError("Cannot determine the master operating mode")
        if master is not None:
            self._publish_zone_readback(master.zone_id, values)
        if reason := room_targets(values).reason:
            raise GreeProtocolError(reason)
        unit = values.get("TemUnit")
        if "TemUnit" in values and not is_bit(unit):
            raise GreeProtocolError("Unknown controller temperature unit")
        return values

    @property
    def energy_settings(self) -> EnergySettings | None:
        """Show the stored limits before users decide whether to enable Save."""
        master = self._master_config()
        if master is None or master.zone_id != 0 or not self.zone_available(0):
            return None
        return decode_energy(self.data[0].values)

    async def async_set_energy_saving(self, enabled: bool) -> None:
        """Toggle Save without resending the stored limits."""
        if type(enabled) is not bool:
            raise GreeProtocolError("Energy saving must be on or off")
        await self._async_set_energy("EnSvSt", int(enabled))

    async def async_set_energy_limit(self, field: str, celsius: float) -> None:
        """Update one stored Save limit in whole degrees Celsius."""
        await self._async_set_energy(field, encode_energy_limit(field, celsius))

    async def _async_set_energy(self, field: str, value: int) -> None:
        """Build and verify the GREE+ master command from one fresh snapshot."""
        master = self._master_config()
        if master is None or master.zone_id != 0:
            raise GreeProtocolError("Energy saving requires the zone 0 master")
        async with self._request_lock:
            self._check_running()
            current = await self._async_poll_zone_with_retry(master)
            self._publish_zone_readback(master.zone_id, current)
            if decode_energy(current) is None:
                raise GreeProtocolError(
                    "Energy saving requires complete controller settings in Celsius"
                )
            if (
                type(current["Pow"]) is not int
                or current["Pow"] != 1
                or type(current["Mod"]) is not int
                or current["Mod"] not in (1, 2, 3, 4)
            ):
                raise GreeProtocolError(
                    "Energy saving requires active Cool, Heat, Dry or Fan mode"
                )
            # The panel accepts individual offsets with Save off. Avoid replaying
            # a stale peer limit or changing Save as a side effect of an edit.
            command = {field: value}
            if current[field] == value:
                return
            expected = {key: current[key] for key in ENERGY_FIELDS}
            expected[field] = value
            await self._async_write_verified(master, command, expected)

    async def async_set_controller_unit(self, zone_id: int, unit: int) -> None:
        """Change the wall panel unit only on an explicit master request."""
        config = self._zones[zone_id]
        if not config.master or zone_id != 0 or not is_bit(unit):
            raise GreeProtocolError("Select the Gree master and a valid temperature unit")
        async with self._request_lock:
            self._check_running()
            current = await self._async_poll_zone_with_retry(config)
            if not is_bit(current.get("TemUnit")):
                raise GreeProtocolError("Controller did not report its temperature unit")
            command = {"TemUnit": unit}
            await self._async_write_verified(config, command, command)
        # The panel keeps each room's raw pair. Read the new interpretation
        # without rewriting any targets or modifying cached status by hand.
        await self.async_request_refresh()

    async def async_set_zone_temperature(
        self, zone_id: int, celsius: float, *, minimum: float, maximum: float
    ) -> None:
        """Resolve the unit under the same lock as the setpoint write."""
        config = self._zones[zone_id]
        if config.master:
            raise GreeProtocolError("Only rooms support target temperatures")
        async with self._request_lock:
            self._check_running()
            master = await self._async_check_room_target()
            master_unit = master.get("TemUnit")
            limits = room_targets(master, minimum, maximum)
            current = await self._async_poll_zone_with_retry(config)
            if current["Pow"] != 1:
                self._publish_zone_readback(zone_id, current)
                return
            previous = self.zone_snapshot(zone_id)
            if previous and any(
                key in previous.values and key not in current
                for key in ("StFahFlg", "TemUnit")
            ):
                raise GreeProtocolError("Incomplete controller temperature status")
            # The unit is global. During a panel change, two consecutive reads
            # can describe different encodings. Wait for consistent status.
            if master_unit is not None and master_unit != current.get("TemUnit", 0):
                raise GreeProtocolError("Controller and room temperature units disagree")
            limits.check(celsius)
            command = encode_setpoint(celsius, current)
            represented = decode_setpoint({**current, **command})
            if represented is None or not limits.minimum <= represented <= limits.maximum:
                raise GreeProtocolError("Rounded target would exceed the room limits")
            expected = dict(command)
            if "TemUnit" in current:
                expected["TemUnit"] = current["TemUnit"]
            await self._async_write_verified(config, command, expected)

    async def async_set_zone_options(
        self, zone_id: int, changes: dict[str, int | float]
    ) -> None:
        """Apply raw options without replaying a room setpoint on power changes."""
        config = self._zones[zone_id]
        command_fields = (
            ("Pow", "Mod", "WdSpd", "Quier")
            if config.master
            else ("Pow", "StTem", "StFahFlg")
        )
        if not changes or not changes.keys() <= set(command_fields):
            raise GreeProtocolError("Command must specify supported zone settings")
        if "StFahFlg" in changes and (
            "StTem" not in changes or not is_bit(changes["StFahFlg"])
        ):
            raise GreeProtocolError("Invalid room setpoint pair")
        if "Mod" in changes and changes["Mod"] not in MASTER_MODE_CODES.values():
            raise GreeProtocolError("Unsupported master operating mode")
        always_open = self.zone_always_open(zone_id)
        if always_open and changes.get("Pow", 1) != 1:
            raise GreeProtocolError("Cannot turn off an always-open room")
        async with self._request_lock:
            self._check_running()
            if "StTem" in changes:
                master = await self._async_check_room_target()
            current = await self._async_poll_zone_with_retry(config)
            if not config.master:
                if self.zone_always_open(zone_id) and changes.get("Pow", current["Pow"]) != 1:
                    self._publish_zone_readback(zone_id, current)
                    if "Pow" in changes:
                        raise GreeProtocolError("Cannot turn off an always-open room")
                    raise GreeProtocolError("Always-open room did not report power on")
                if "StTem" in changes and (
                    ("StFahFlg" in current) != ("StFahFlg" in changes)
                    or (current.get("TemUnit") == 1 and "StFahFlg" not in changes)
                ):
                    raise GreeProtocolError("Incomplete or unsupported room setpoint pair")
                if "StTem" in changes:
                    target = decode_setpoint({**current, **changes})
                    if target is None or master.get("TemUnit", 0) != current.get("TemUnit", 0):
                        raise GreeProtocolError("Invalid room temperature or unit")
                    room_targets(master).check(target)
                await self._async_write_verified(config, changes, changes)
                return

            if changes.get("Mod") == MASTER_MODE_CODES["auto"] and current.get("EnSvSt") == 1:
                self._publish_zone_readback(zone_id, current)
                raise GreeProtocolError(
                    "Auto is unavailable while Energy saving (Save) is on. "
                    "Turn off Energy saving on the controller, then select Auto."
                )
            merged = dict(current)
            merged.update(changes)

            # Recheck under the lock in case the wall controller changed mode.
            # Full master packets carry fan fields even for power-only commands.
            if changes.keys() & {"WdSpd", "Quier"}:
                for state in (current, merged):
                    error = fan_change_error(
                        state,
                        turbo=changes.get("WdSpd") == TURBO_SPEED,
                        quiet=bool(changes.get("Quier")),
                    )
                    if error:
                        self._publish_zone_readback(zone_id, current)
                        raise GreeProtocolError(error)

            command = {field: merged[field] for field in command_fields}
            await self._async_write_verified(config, command, changes)

    async def _async_write_verified(
        self,
        config: ZoneConfig,
        command: Mapping[str, int | float],
        expected: Mapping[str, int | float],
    ) -> None:
        """Send once under the request lock, publishing each actual readback."""
        zone_id = config.zone_id
        self._check_running()
        await self.client.async_set_options(zone_id, command)
        for attempt in range(2):
            if attempt:
                # Some firmware acknowledges a setting before status catches up.
                await asyncio.sleep(COMMAND_VERIFY_DELAY_SECONDS)
            readback = await self._async_poll_zone_with_retry(config)
            self._publish_zone_readback(zone_id, readback)
            mismatched = [
                field
                for field, value in expected.items()
                if readback.get(field) != value
                or (
                    field in ("StTem", "StFahFlg", *ENERGY_FIELDS)
                    and type(readback.get(field)) is not int
                )
            ]
            if not mismatched:
                return

        labels = {
            "Pow": "power",
            "Mod": "operating mode",
            "WdSpd": "fan speed",
            "Quier": "quiet mode",
            "StTem": "target temperature",
            "StFahFlg": "target temperature",
            "TemUnit": "controller temperature unit",
            "EnSvSt": "energy saving",
            HEAT_MAX: "energy saving heating limit",
            COOL_MIN: "energy saving cooling and drying limit",
            "HSvStTemMaxFlg": "energy saving heating limit flag",
            "CSvStTemMinFlg": "energy saving cooling and drying limit flag",
        }
        settings = ", ".join(dict.fromkeys(labels[field] for field in mismatched))
        raise GreeCommandVerificationError(
            f"Controller did not apply the requested {settings} for zone {zone_id}; "
            "the displayed state reflects the controller's actual settings"
        )

    def _publish_zone_readback(self, zone_id: int, values: dict[str, Any]) -> None:
        """Publish validated actual state even when a command did not take effect."""
        updated = dict(self.data)
        updated[zone_id] = ZoneSnapshot(values=values, last_success=dt_util.utcnow())
        self.async_set_updated_data(updated)

    async def _async_poll_zone_with_retry(self, config: ZoneConfig) -> dict[str, Any]:
        """Poll one zone, retrying only transient communication failures."""
        if config.master:
            columns, required = MASTER_STATUS_COLUMNS, MASTER_REQUIRED_COLUMNS
        else:
            columns, required = ZONE_STATUS_COLUMNS, ZONE_REQUIRED_COLUMNS
        for attempt in range(POLL_RETRIES + 1):
            try:
                values = await self.client.async_get_status(config.zone_id, columns)
                self.client.require_columns(values, required)
                if zone := open_zone_id(values):
                    self._protected_zones.add(zone)
                return values
            except GreeCommunicationError:
                if attempt >= POLL_RETRIES:
                    raise
                await asyncio.sleep(POLL_GAP_SECONDS)
        raise AssertionError("Unreachable retry state")

    def _failed_snapshot(self, zone_id: int, err: GreeError) -> ZoneSnapshot:
        previous = self.data.get(zone_id)
        return ZoneSnapshot(
            values=dict(previous.values) if previous is not None else {},
            last_success=previous.last_success if previous is not None else None,
            consecutive_failures=(
                previous.consecutive_failures + 1 if previous is not None else 1
            ),
            last_error=str(err),
        )
