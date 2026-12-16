"""Master diagnostic entities with simulated coordinator snapshots."""

import asyncio
import sys
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

import pytest


@pytest.fixture
def diagnostics(runtime_modules, monkeypatch):
    """Use the real coordinator with a client that has no I/O methods."""
    module, _, _ = runtime_modules

    class CoordinatorEntity:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

    monkeypatch.setattr(
        sys.modules["homeassistant.helpers.update_coordinator"],
        "CoordinatorEntity",
        CoordinatorEntity,
        raising=False,
    )
    modules = {
        "homeassistant.components.binary_sensor": SimpleNamespace(
            BinarySensorEntity=object,
            BinarySensorDeviceClass=SimpleNamespace(PROBLEM="problem"),
        ),
        "homeassistant.components.sensor": SimpleNamespace(
            SensorEntity=object, SensorDeviceClass=SimpleNamespace(ENUM="enum")
        ),
        "homeassistant.config_entries": SimpleNamespace(ConfigEntry=object),
        "homeassistant.const": SimpleNamespace(
            EntityCategory=SimpleNamespace(DIAGNOSTIC="diagnostic")
        ),
        "homeassistant.helpers.device_registry": SimpleNamespace(DeviceInfo=dict),
        "homeassistant.helpers.entity_platform": SimpleNamespace(
            AddConfigEntryEntitiesCallback=object
        ),
    }
    with patch.dict(sys.modules, modules):
        binary = import_module("staged_gree.binary_sensor")

    coordinator = module.GreeDuctedCoordinator(None, SimpleNamespace(mac="controller"))
    coordinator.register_zone(module.ZoneConfig(7, True, 3))
    coordinator.register_zone(module.ZoneConfig(0, False, 3))

    def setup(entry_id="entry"):
        entry = SimpleNamespace(
            entry_id=entry_id,
            data={"master": {"zone_id": 7}},
            runtime_data=coordinator,
        )
        entities = []
        asyncio.run(binary.async_setup_entry(None, entry, entities.extend))
        assert len(entities) == 1
        return {entity._attr_translation_key: entity for entity in entities}

    return setup, coordinator, module.ZoneSnapshot


def test_master_device_identity_and_defaults(diagnostics):
    setup, coordinator, _ = diagnostics
    entities = setup()
    assert set(entities) == {"problem"}
    assert entities["problem"]._attr_device_class == "problem"
    recreated = setup("replacement")
    coordinator.client.mac = "other"
    other = setup("other")
    for key, entity in entities.items():
        assert entity._attr_entity_category == "diagnostic"
        assert entity._attr_entity_registry_enabled_default is (key == "problem")
        assert entity._attr_device_info == {"identifiers": {("gree", "entry")}}
        assert entity._attr_unique_id == f"gree_ducted_controller_{key}"
        assert recreated[key]._attr_unique_id == entity._attr_unique_id
        assert other[key]._attr_unique_id != entity._attr_unique_id


def test_only_configured_master_controls_availability_and_state(diagnostics):
    setup, coordinator, snapshot = diagnostics
    entities = setup()
    coordinator.data[0] = snapshot({"AllErr": 1, "Dred": 3})
    assert not any(entity.available for entity in entities.values())
    assert entities["problem"].is_on is None

    coordinator.data[7] = snapshot({"Pow": 0, "AllErr": 0, "Dred": 0})
    assert all(entity.available for entity in entities.values())
    assert entities["problem"].is_on is False
    coordinator.data[7] = snapshot({"Pow": 0}, consecutive_failures=3)
    assert not any(entity.available for entity in entities.values())


@pytest.mark.parametrize("value", [None, False, True, -1, 1.0, "1", [], {}, 0, 1, 3])
def test_fault_readback(diagnostics, value):
    setup, coordinator, snapshot = diagnostics
    entity = setup()["problem"]
    coordinator.data[7] = snapshot({"Pow": 0, "AllErr": value})
    expected = bool(value) if type(value) is int and value >= 0 else None
    assert entity.is_on is expected
    coordinator.data[7] = snapshot({"Pow": 1})
    assert entity.is_on is None
