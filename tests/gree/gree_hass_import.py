"""Load the staged Gree package without requiring Home Assistant locally."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path


def load_protocol_modules():
    root = (
        Path(__file__).parents[2]
        / "custom_components"
        / "gree"
    )
    package_name = "staged_gree"
    package = types.ModuleType(package_name)
    package.__path__ = [str(root)]
    sys.modules.setdefault(package_name, package)

    loaded = {}
    for name in ("const", "exceptions", "protocol"):
        qualified = f"{package_name}.{name}"
        if qualified in sys.modules:
            loaded[name] = sys.modules[qualified]
            continue
        spec = importlib.util.spec_from_file_location(qualified, root / f"{name}.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[qualified] = module
        spec.loader.exec_module(module)
        loaded[name] = module
    return loaded["protocol"], loaded["exceptions"]
