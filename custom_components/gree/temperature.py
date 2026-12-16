"""Room setpoints in native Celsius, independent of the configured HA limits."""

from collections.abc import Mapping
from math import ceil, floor
from typing import Any

from .const import MAX_TARGET_C, SETPOINT_OFFSET_C
from .exceptions import GreeProtocolError

MAX_RAW_SETPOINT = MAX_TARGET_C - SETPOINT_OFFSET_C


def is_bit(value: Any) -> bool:
    """Accept only the two integer values used for TemUnit and StFahFlg."""
    return type(value) is int and value in (0, 1)


def decode_setpoint(values: Mapping[str, Any]) -> float | None:
    """Decode one room snapshot. Legacy status omits the unit and half bit."""
    raw = values.get("StTem")
    unit = values.get("TemUnit", 0)
    bit = values.get("StFahFlg", 0)
    if type(raw) is not int or not 0 <= raw <= MAX_RAW_SETPOINT:
        return None
    if not is_bit(unit) or not is_bit(bit):
        return None
    whole = SETPOINT_OFFSET_C + raw
    if unit == 0:
        return whole + bit / 2
    if "StFahFlg" not in values:
        return None

    # The bit selects the integer °F below or above this whole °C value.
    # Accept either flag for 61°F and for exact whole-degree conversions.
    exact = whole * 9 / 5 + 32
    fahrenheit = ceil(exact) if bit else floor(exact)
    return (max(61, fahrenheit) - 32) * 5 / 9


def encode_setpoint(celsius: float, current: Mapping[str, Any]) -> dict[str, int]:
    """Encode a native HA target using the controller's current representation."""
    if not SETPOINT_OFFSET_C <= celsius <= SETPOINT_OFFSET_C + MAX_RAW_SETPOINT:
        raise GreeProtocolError("Target temperature is outside the controller range")
    if decode_setpoint(current) is None:
        raise GreeProtocolError("Cannot determine the controller's setpoint encoding")
    if "StFahFlg" not in current:
        # Older controllers expose only whole Celsius degrees.
        return {"StTem": round(celsius - SETPOINT_OFFSET_C)}
    if current.get("TemUnit") == 1:
        fahrenheit = round(celsius * 9 / 5 + 32)
        represented = (fahrenheit - 32) * 5 / 9
        whole = round(represented)
        # GREE+ 5001 TempDataFRec sets the flag only for the higher of
        # two °F choices. At 16°C the only available choice is 61°F.
        bit = int(whole > SETPOINT_OFFSET_C and represented > whole)
    else:
        whole, bit = divmod(round(celsius * 2), 2)
    return {"StTem": whole - SETPOINT_OFFSET_C, "StFahFlg": bit}
