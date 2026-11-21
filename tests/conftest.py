"""Load the integration without Home Assistant.

The few HA names the non-platform modules import are stubbed, and the package is
registered by path WITHOUT running its __init__.py; load_integration_init() runs it
on demand (it only needs the stubs below plus voluptuous).
"""
import sys
import types
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "deyecloud"


def _module(name: str, **attrs) -> types.ModuleType:
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod
    return mod


class _DataUpdateCoordinator:
    def __init__(self, hass=None, logger=None, name=None, update_interval=None):
        self.hass, self.data = hass, None

    def async_set_updated_data(self, data):
        self.data = data


class _UpdateFailed(Exception):
    pass


class HomeAssistantError(Exception):
    pass


class ConfigEntryNotReady(HomeAssistantError):
    pass


def _ensure_list(value):
    return value if isinstance(value, list) else [value]


_module("homeassistant")
_module("homeassistant.helpers")
_module("homeassistant.helpers.update_coordinator",
        DataUpdateCoordinator=_DataUpdateCoordinator, UpdateFailed=_UpdateFailed)
_module("homeassistant.config_entries", ConfigEntry=object)
_module("homeassistant.core", HomeAssistant=object, ServiceCall=object)
_module("homeassistant.exceptions", HomeAssistantError=HomeAssistantError,
        ConfigEntryNotReady=ConfigEntryNotReady)
_module("homeassistant.helpers.config_validation",
        boolean=bool, string=str, ensure_list=_ensure_list)
_module("homeassistant.helpers.event", async_track_time_change=lambda *a, **k: None)

_pkg = types.ModuleType("deyecloud")
_pkg.__path__ = [str(PKG_DIR)]
_pkg.__package__ = "deyecloud"
sys.modules["deyecloud"] = _pkg


def load_integration_init():
    """Run custom_components/deyecloud/__init__.py inside the stub package once."""
    if not hasattr(_pkg, "async_migrate_entry"):
        path = PKG_DIR / "__init__.py"
        _pkg.__file__ = str(path)
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), _pkg.__dict__)
    return _pkg
