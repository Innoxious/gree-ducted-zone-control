"""Controller-wide room target limits in Celsius."""

from collections.abc import Mapping
from typing import Any

from .const import (
    CONF_MAX_TEMP,
    CONF_MIN_TEMP,
    DEFAULT_MAX_TEMP,
    DEFAULT_MIN_TEMP,
    MAX_TARGET_C,
    MIN_TARGET_C,
    TARGET_LIMIT_STEP_C,
)


def target_limit(value: Any) -> float:
    """Validate a limit, including values typed directly into a number selector."""
    try:
        limit = float(value)
    except (TypeError, ValueError, OverflowError) as err:
        raise ValueError("Expected a room target limit in Celsius") from err
    if not MIN_TARGET_C <= limit <= MAX_TARGET_C or limit % TARGET_LIMIT_STEP_C:
        raise ValueError("Room target limits must be 16–30°C in 0.5°C steps")
    return limit


def target_limits(*configs: Mapping[str, Any]) -> dict[str, float]:
    """Resolve entry options or all YAML zones before applying controller defaults."""
    limits = {}
    for config in configs:
        for key in (CONF_MIN_TEMP, CONF_MAX_TEMP):
            if key in config:
                value = target_limit(config[key])
                if key in limits and limits[key] != value:
                    raise ValueError("Room target limits must agree across the controller")
                limits[key] = value
    limits.setdefault(CONF_MIN_TEMP, DEFAULT_MIN_TEMP)
    limits.setdefault(CONF_MAX_TEMP, DEFAULT_MAX_TEMP)
    if limits[CONF_MIN_TEMP] >= limits[CONF_MAX_TEMP]:
        raise ValueError("Minimum room target must be below the maximum")
    return limits
