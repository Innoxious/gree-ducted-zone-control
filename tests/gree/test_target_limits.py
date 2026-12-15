"""Offline checks for room limits shared by the wizard, options and YAML."""

from importlib import import_module

import pytest
from gree_hass_import import load_protocol_modules

load_protocol_modules()
target_limits = import_module("staged_gree.limits").target_limits


def test_missing_limits_retain_the_original_range():
    defaults = {"min_temp": 16, "max_temp": 21}
    assert target_limits({}) == defaults
    assert target_limits({"master": True}, {"zone_id": 1}) == defaults
    assert target_limits({"max_temp": 30}) == {**defaults, "max_temp": 30}
    assert target_limits({"min_temp": 20.5}) == {**defaults, "min_temp": 20.5}


def test_yaml_limits_apply_to_all_zones_in_any_order():
    master = {"master": True, "min_temp": "18.5", "max_temp": 30}
    room = {"zone_id": 1}
    expected = {"min_temp": 18.5, "max_temp": 30}
    assert target_limits(room, master) == expected
    assert target_limits(master, room, {"min_temp": 18.5}) == expected
    with pytest.raises(ValueError, match="agree"):
        target_limits(master, {"min_temp": 18})


@pytest.mark.parametrize(
    "options",
    [
        {"min_temp": 15.5},
        {"max_temp": 30.5},
        {"min_temp": 16.25},
        {"max_temp": 29.75},
        {"min_temp": 21},
        {"min_temp": 25, "max_temp": 20},
        {"max_temp": float("nan")},
        {"max_temp": float("inf")},
        {"max_temp": None},
        {"min_temp": "invalid"},
    ],
)
def test_invalid_limits_are_rejected(options):
    with pytest.raises(ValueError):
        target_limits(options)
