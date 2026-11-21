"""Writes through DeyeCoordinator.async_write_setting (review regressions)."""
import asyncio
import importlib

import pytest

api = importlib.import_module("deyecloud.api")
coordinator = importlib.import_module("deyecloud.coordinator")
profiles = importlib.import_module("deyecloud.profiles")
settings = importlib.import_module("deyecloud.settings")


class _Client(api.DeyeCloudClient):
    """Real client; each command takes a real (tiny) await, so writes can interleave."""

    def __init__(self, profile=profiles.THREE_PHASE_HYBRID):
        super().__init__("id", "secret", "e", "p", device_sn="SN1", rated_power=8000, profile=profile)
        self.orders = []

    async def _order(self, path, payload):
        await asyncio.sleep(0)
        self.orders.append((path, payload))
        return {"status": 666}


def _coordinator(data, profile=profiles.THREE_PHASE_HYBRID):
    c = object.__new__(coordinator.DeyeCoordinator)
    c.client = _Client(profile)
    c.data = data
    c._write_lock = asyncio.Lock()
    c._config_dirty = c._settings_dirty = False
    c._config_gen = 0
    return c


SCHEDULE = [
    {"time": "00:00", "grid_charge": False, "generator": False, "soc": 10, "power": 8000},
    {"time": "02:00", "grid_charge": True,  "generator": False, "soc": 100, "power": 5000},
    {"time": "06:00", "grid_charge": False, "generator": False, "soc": 10, "power": 8000},
]


def test_back_to_back_tou_edits_keep_each_other():
    # Regression: the second edit read the cache before the first had updated it.
    c = _coordinator({"tou_slots": SCHEDULE})

    async def both():
        await asyncio.gather(c.async_write_setting("charge_soc", 80),
                             c.async_write_setting("charge_end", "07:00"))
    asyncio.run(both())
    last = c.client.orders[-1][1]["timeUseSettingItems"]
    assert (last[1]["soc"], last[2]["time"]) == (80, "07:00")


def test_optimistic_time_is_snapped_like_the_inverter():
    c = _coordinator({"tou_slots": SCHEDULE})
    asyncio.run(c.async_write_setting("charge_start", "01:58"))
    assert c.data["charge_start"] == "01:55"
    assert c.data["tou_slots"][1]["time"] == "01:55"


def test_three_window_fallback_with_none_values_uses_defaults():
    # Regression: data.get(k, default) returned None -> int(None).
    c = _coordinator({"charge_soc": None, "discharge_soc": None, "charge_start": None})
    asyncio.run(c.async_write_setting("charge_end", "15:00"))
    items = c.client.orders[-1][1]["timeUseSettingItems"]
    d = api.TOU_DEFAULTS
    assert [(i["time"], i["soc"]) for i in items[:3]] == [
        ("00:00", d["discharge_soc"]), (d["charge_start"], d["charge_soc"]), ("15:00", d["discharge_soc"])]


def test_time_of_use_has_one_source_per_profile():
    # Regression: on three-phase a written time_of_use was carried forever and masked
    # the TOU config's tou_enabled.
    assert settings.time_of_use_key(profiles.THREE_PHASE_HYBRID) == "tou_enabled"
    assert settings.time_of_use_key(profiles.SINGLE_PHASE_LP1) == "time_of_use"
    c = _coordinator({"tou_enabled": False})
    asyncio.run(c.async_write_setting("time_of_use", True))
    assert c.data["tou_enabled"] is True  # optimistic value lands on the source the switch reads


def test_failed_write_still_marks_dirty():
    c = _coordinator({})
    with pytest.raises(api.DeyeApiError):
        asyncio.run(c.async_write_setting("peak_shaving_power", 2000))  # state unknown
    assert c._config_dirty and c.client.orders == []
