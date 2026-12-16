"""Native Save settings on the Gree ducted zone controller."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .const import MAX_TARGET_C, MIN_TARGET_C, SETPOINT_OFFSET_C
from .exceptions import GreeProtocolError
from .temperature import is_bit

HEAT_MAX = "HeatSvStTemMax"
COOL_MIN = "CoolSvStTemMin"
_BIT_FIELDS = ("TemUnit", "EnSvSt", "HSvStTemMaxFlg", "CSvStTemMinFlg")
ENERGY_FIELDS = (*_BIT_FIELDS, HEAT_MAX, COOL_MIN)


@dataclass(frozen=True, slots=True)
class EnergySettings:
    """Independent whole-degree limits, including when Save is off."""

    enabled: bool
    heat_max: int
    cool_min: int


def decode_energy(values: Mapping[str, Any]) -> EnergySettings | None:
    """Read a complete Celsius Save snapshot without defaulting omitted fields."""
    # GREE+ 5001 uses the two flags only for its Fahrenheit lookup. The
    # Celsius picker compares the whole-degree offsets directly in each mode.
    for field in _BIT_FIELDS:
        if not is_bit(values.get(field)):
            return None
    if values["TemUnit"] != 0:
        return None
    for field in (HEAT_MAX, COOL_MIN):
        raw = values.get(field)
        if type(raw) is not int or not 0 <= raw <= MAX_TARGET_C - SETPOINT_OFFSET_C:
            return None
    return EnergySettings(
        enabled=bool(values["EnSvSt"]),
        heat_max=values[HEAT_MAX] + SETPOINT_OFFSET_C,
        cool_min=values[COOL_MIN] + SETPOINT_OFFSET_C,
    )


def encode_energy_limit(field: str, celsius: float) -> int:
    """Validate the GREE+ 5000 Save picker range without rounding user input."""
    if field not in (HEAT_MAX, COOL_MIN):
        raise GreeProtocolError("Unknown energy saving limit")
    if (
        type(celsius) not in (int, float)
        or not MIN_TARGET_C <= celsius <= MAX_TARGET_C
        or celsius % 1
    ):
        raise GreeProtocolError("Energy saving limits must be whole degrees from 16–30°C")
    return int(celsius) - SETPOINT_OFFSET_C
