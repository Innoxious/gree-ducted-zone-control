"""Small HA interface fakes for exercising the real coordinator and actions.

These do not emulate HA setup or its entity lifecycle; deployment verification
against a running Home Assistant instance covers registration and real API calls.
"""

import importlib.util
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest
import voluptuous as vol
from gree_hass_import import load_protocol_modules


@pytest.fixture
def runtime_modules(monkeypatch):
    load_protocol_modules()

    class FakeCoordinator:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, hass, *args, **kwargs):
            self.hass = hass
            self.data = {}

        def async_set_updated_data(self, data):
            self.data = data

    class ServiceValidationError(Exception):
        pass

    modules = {
        "homeassistant": {},
        "homeassistant.core": {
            "HomeAssistant": object,
            "callback": lambda f: f,
            "ServiceCall": object,
            "ServiceResponse": dict,
            "SupportsResponse": types.SimpleNamespace(ONLY="only"),
        },
        "homeassistant.helpers": {},
        "homeassistant.helpers.event": {
            "async_track_time_interval": lambda *a, **kw: None
        },
        "homeassistant.helpers.start": {"async_at_start": lambda *a: None},
        "homeassistant.helpers.update_coordinator": {
            "DataUpdateCoordinator": FakeCoordinator
        },
        "homeassistant.helpers.config_validation": {
            "entity_id": vol.Match(r"^[a-z_]+\.[a-z0-9_]+$")
        },
        "homeassistant.exceptions": {
            "HomeAssistantError": RuntimeError,
            "ServiceValidationError": ServiceValidationError,
        },
        "homeassistant.util": {},
        "homeassistant.util.dt": {"utcnow": lambda: datetime.now(timezone.utc)},
    }
    for name, attributes in modules.items():
        module = types.ModuleType(name)
        module.__dict__.update(attributes)
        monkeypatch.setitem(sys.modules, name, module)

    root = Path(__file__).parents[2] / "custom_components" / "gree"
    loaded = []
    for name in ("coordinator", "services"):
        qualified = "staged_gree." + name
        spec = importlib.util.spec_from_file_location(qualified, root / (name + ".py"))
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, qualified, module)
        spec.loader.exec_module(module)
        loaded.append(module)
    return (*loaded, ServiceValidationError)
