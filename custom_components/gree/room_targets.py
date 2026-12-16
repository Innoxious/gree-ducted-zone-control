"""LE60 room temperature restrictions from the master controller."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .const import MAX_TARGET_C, MIN_TARGET_C
from .energy import COOL_MIN, HEAT_MAX
from .exceptions import GreeProtocolError
from .protocol import master_mode
from .temperature import decode_setpoint


@dataclass(frozen=True, slots=True)
class TargetRange:
    """Keep a valid display range even when the panel owns the target."""

    minimum: float
    maximum: float
    reason: str | None = None
    fixed: float | None = None

    def check(self, value: float) -> None:
        if self.reason:
            raise GreeProtocolError(self.reason)
        if not self.minimum <= value <= self.maximum:
            raise GreeProtocolError(
                f"Temperature must be between {self.minimum:g} and {self.maximum:g}°C"
            )


def room_targets(
    master: Mapping[str, Any], minimum: float = MIN_TARGET_C, maximum: float = MAX_TARGET_C
) -> TargetRange:
    """Intersect the HA settings with an active, mode-specific panel limit."""
    mode = master_mode(master)
    if mode == "auto":
        return TargetRange(minimum, maximum, "Master Auto mode controls room temperatures")
    if mode in (None, "off"):
        return TargetRange(minimum, maximum)
    if mode == "heat" and master.get("OMod") == 1:
        return TargetRange(minimum, maximum, "Holiday fixes the target at 8°C", 8)
    if mode == "dry" and master.get("LowDeHumi") == 1:
        return TargetRange(minimum, maximum, "Low-temperature Dry fixes the target at 12°C", 12)
    # The GREE+ room plugin gates its I-Demand lock on InProtocol < 21.
    protocol = master.get("InProtocol")
    if master.get("Demand") == 1 and type(protocol) is int and 0 < protocol < 21:
        return TargetRange(minimum, maximum, "I-Demand controls room temperatures")
    if master.get("EnSvSt") != 1 or mode == "fan_only":
        return TargetRange(minimum, maximum)

    heat = mode == "heat"
    column = HEAT_MAX if heat else COOL_MIN
    unit = master.get("TemUnit")
    flag = master.get("HSvStTemMaxFlg" if heat else "CSvStTemMinFlg") if unit == 1 else 0
    limit = decode_setpoint({"StTem": master.get(column), "TemUnit": unit, "StFahFlg": flag})
    if limit is None:
        return TargetRange(minimum, maximum, "Cannot read the active Save temperature limit")
    lower = minimum if heat else max(minimum, limit)
    upper = min(maximum, limit) if heat else maximum
    if lower > upper:
        return TargetRange(minimum, maximum, "Save and Home Assistant temperature limits conflict")
    return TargetRange(lower, upper)
