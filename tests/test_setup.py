"""Config entry migration (profile pinning) and set_tou_schedule targeting."""
import asyncio
import importlib

import pytest

from conftest import ConfigEntryNotReady, HomeAssistantError, load_integration_init

integration = load_integration_init()
api = importlib.import_module("deyecloud.api")


class _Hass:
    def __init__(self):
        self.data = {}
        self.config_entries = self

    async def async_add_executor_job(self, func, *args):
        return func(*args)

    def async_update_entry(self, entry, data=None, version=None):
        entry.data, entry.version = data, version


class _Entry:
    def __init__(self, version=1):
        self.version = version
        self.data = {"app_id": "a", "app_secret": "s", "email": "e", "password": "p",
                     "device_sn": "SN1", "server": "Europe"}
        self.options = {}


def _latest(keys):
    def post(self, path, payload, auth=True):
        assert path == "/device/latest"
        return {"success": True,
                "deviceDataList": [{"dataList": [{"key": k, "value": "1"} for k in keys]}]}
    return post


@pytest.mark.parametrize("keys, profile", [
    (["GridVoltageL1L2", "TotalDCInputPower"], "single_phase_lp1"),
    (["GridVoltageL1", "GridVoltageL2", "GridVoltageL3"], "three_phase_hybrid"),
])
def test_migration_pins_the_detected_profile(monkeypatch, keys, profile):
    monkeypatch.setattr(api.DeyeCloudClient, "_post", _latest(keys))
    entry = _Entry()
    assert asyncio.run(integration.async_migrate_entry(_Hass(), entry))
    assert entry.version == 2
    assert entry.data["profile"] == profile
    assert entry.data["device_sn"] == "SN1"


def _down(self, path, payload, auth=True):
    raise api.DeyeApiError("network down")


def test_failed_detection_is_not_pinned_and_setup_retries(monkeypatch):
    # Regression: a failed read used to pin three-phase for good.
    monkeypatch.setattr(api.DeyeCloudClient, "_post", _down)
    entry, hass = _Entry(), _Hass()
    assert asyncio.run(integration.async_migrate_entry(hass, entry))
    assert entry.version == 2 and "profile" not in entry.data
    with pytest.raises(ConfigEntryNotReady):
        asyncio.run(integration.async_setup_entry(hass, entry))
    assert "profile" not in entry.data
    # Next setup attempt with the inverter readable: detected and pinned then.
    monkeypatch.setattr(api.DeyeCloudClient, "_post", _latest(["GridVoltageL1L2"]))
    asyncio.run(integration._async_pin_profile(hass, entry, version=2))
    assert entry.data["profile"] == "single_phase_lp1"


class _Coord:
    def __init__(self):
        self.written = []
        self.dirty = False
        coord = self

        class _Client:
            async def set_tou_slots(self, slots):
                coord.written.append(slots)
        self.client = _Client()

    def mark_config_dirty(self):
        self.dirty = True

    async def async_request_refresh(self):
        pass


class _Call:
    def __init__(self, **data):
        self.data = {"slots": [{"time": "00:00", "soc": 10}], **data}


def _service(coordinators):
    hass = _Hass()
    hass.data["deyecloud"] = coordinators
    return integration._make_set_tou_schedule(hass)


def test_service_defaults_to_the_only_inverter():
    only = _Coord()
    asyncio.run(_service({"e1": only})(_Call()))
    assert len(only.written) == 1 and only.dirty


def test_service_needs_a_target_with_several_inverters():
    a, b = _Coord(), _Coord()
    with pytest.raises(HomeAssistantError, match="config_entry_id"):
        asyncio.run(_service({"e1": a, "e2": b})(_Call()))
    asyncio.run(_service({"e1": a, "e2": b})(_Call(config_entry_id="e2")))
    assert a.written == [] and len(b.written) == 1


def test_service_unknown_target():
    with pytest.raises(HomeAssistantError, match="no loaded inverter"):
        asyncio.run(_service({"e1": _Coord()})(_Call(config_entry_id="nope")))
