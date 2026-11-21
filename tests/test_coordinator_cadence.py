"""Cadence + dirty-flag logic for DeyeCoordinator.

Exercises the real production methods without the Home Assistant test harness
(HA stubs in conftest.py) by building the instance with object.__new__ and
setting only the attributes those methods use.
"""
import asyncio
import importlib

coordinator = importlib.import_module("deyecloud.coordinator")
api = importlib.import_module("deyecloud.api")
profiles = importlib.import_module("deyecloud.profiles")
DeyeCoordinator = coordinator.DeyeCoordinator


def _make(config_interval=900, settings_interval=21600, settings_retry=1800):
    c = object.__new__(DeyeCoordinator)
    c._config_interval = config_interval
    c._settings_interval = settings_interval
    c._settings_retry = settings_retry
    c._last_config_read = 0.0
    c._next_settings_read = 0.0
    c._config_dirty = False
    c._settings_dirty = False
    c._settings_busy = False
    c._settings_keys = frozenset()
    c._config_gen = 0
    c._failing = set()
    c.client = _Client()
    c.data = {}  # not the first refresh (that one defers the settings read)
    return c


class _Client:
    """Records the config reads. read_settings is the only one sent through the logger."""

    profile = profiles.SINGLE_PHASE_LP1  # has a register map

    def __init__(self, settings_error=None, during_settings=None, settings=None):
        self.calls = []
        self.system = {"work_mode": "SELLING_FIRST"}  # what the cloud cache holds
        self._settings = {"grid_charge": True} if settings is None else settings
        self._settings_error = settings_error
        self._during_settings = during_settings

    def read_config(self, path):
        if path == "/config/system":
            self.calls.append("system")
            return {"systemWorkMode": self.system["work_mode"]}
        self.calls.append("battery")
        return {}

    def read_tou(self):
        self.calls.append("tou")
        return {"tou_slots": []}

    async def read_settings(self):
        self.calls.append("settings")
        if self._during_settings:
            self._during_settings()
        if self._settings_error:
            raise self._settings_error
        return dict(self._settings)

    def read_alerts(self):
        self.calls.append("alerts")
        return {"active_alerts": []}


class _Hass:
    def __init__(self):
        self.tasks = []

    async def async_add_executor_job(self, func, *args):
        return func(*args)

    def async_create_background_task(self, coro, name):
        self.tasks.append(asyncio.ensure_future(coro))


def _read_config(c, client):
    """One config poll as the real coordinator runs it: the poll's data becomes
    coordinator.data, then the background register read (if started) finishes."""
    c.client = client
    c.hass = _Hass()
    data = {"battery_soc": 50}

    async def poll():
        await c._read_config(data)
        c.data = data
        await asyncio.gather(*c.hass.tasks)
    asyncio.run(poll())
    return c.data


def test_config_due_on_first_run():
    c = _make()
    assert c._config_due() is True  # _last_config_read == 0 → must read


def test_config_not_due_within_interval(monkeypatch):
    c = _make(config_interval=900)
    now = [1000.0]
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: now[0])
    c._last_config_read = now[0]
    now[0] += 300  # 5 min later, < 15 min
    assert c._config_due() is False


def test_config_due_after_interval(monkeypatch):
    c = _make(config_interval=900)
    now = [1000.0]
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: now[0])
    c._last_config_read = now[0]
    now[0] += 900  # exactly 15 min later
    assert c._config_due() is True


def test_dirty_flag_forces_read(monkeypatch):
    c = _make(config_interval=900)
    now = [1000.0]
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: now[0])
    c._last_config_read = now[0]
    now[0] += 60  # only 1 min later
    assert c._config_due() is False
    c.mark_config_dirty()
    assert c._config_due() is True  # override regardless of interval


def test_settings_command_due_on_first_run():
    assert _make()._settings_due() is True


def test_settings_command_not_due_on_a_regular_config_read(monkeypatch):
    c = _make(config_interval=900, settings_interval=21600)
    now = [1000.0]
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: now[0])
    c._last_config_read = now[0]
    c._next_settings_read = now[0] + 21600
    now[0] += 900  # the 15-min config read is due, the live register read is not
    assert c._config_due() is True
    assert c._settings_due() is False


def test_settings_command_due_after_its_own_interval(monkeypatch):
    c = _make(settings_interval=21600)
    now = [1000.0]
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: now[0])
    c._next_settings_read = now[0] + 21600
    now[0] += 21600
    assert c._settings_due() is True


def test_dirty_flag_forces_settings_command(monkeypatch):
    c = _make()
    now = [1000.0]
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: now[0])
    c._next_settings_read = now[0] + 21600
    assert c._settings_due() is False
    c.mark_config_dirty()
    assert c._settings_due() is True


def test_regular_config_read_skips_the_settings_command(monkeypatch):
    c = _make()
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: 1000.0)
    c._next_settings_read = 1000.0 + 21600
    client = _Client()
    _read_config(c, client)
    assert client.calls == ["system", "battery", "tou", "alerts"]


def test_settings_command_sent_when_due_then_rescheduled(monkeypatch):
    c = _make(settings_interval=21600)
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: 1000.0)
    client = _Client()
    data = _read_config(c, client)
    assert client.calls == ["system", "battery", "tou", "alerts", "settings"]
    assert data["grid_charge"] is True
    assert c._next_settings_read == 1000.0 + 21600
    assert c._settings_due() is False


def test_failed_settings_command_backs_off(monkeypatch):
    c = _make(settings_retry=1800)
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: 1000.0)
    c.mark_config_dirty()
    _read_config(c, _Client(settings_error=api.DeyeApiError("status 500, error 540")))
    assert c._next_settings_read == 1000.0 + 1800
    assert c._settings_due() is False  # no retry on the next poll, even after a write
    assert c._config_due() is False    # system + TOU were read, so the config read counts


def test_write_during_read_keeps_settings_command_due(monkeypatch):
    c = _make()
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: 1000.0)
    c.data = {"grid_charge": False}  # optimistic value from the write
    data = _read_config(c, _Client(during_settings=c.mark_config_dirty))
    assert data["grid_charge"] is False  # the register read is not merged over the write
    assert c._settings_due() is True
    assert c._config_due() is True


def test_regular_read_keeps_register_values_over_the_cloud_cache(monkeypatch):
    c = _make()
    now = [1000.0]
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: now[0])
    client = _Client(settings={"work_mode": "ZERO_EXPORT_TO_CT", "grid_charge": True})
    c.data = _read_config(c, client)  # first read: the registers win
    assert c.data["work_mode"] == "ZERO_EXPORT_TO_CT"
    now[0] += 900
    data = _read_config(c, client)    # regular read: no command, the cache says SELLING_FIRST
    assert client.calls[-4:] == ["system", "battery", "tou", "alerts"]
    assert data["work_mode"] == "ZERO_EXPORT_TO_CT"


def test_failed_settings_command_keeps_the_written_value(monkeypatch):
    c = _make()
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: 1000.0)
    c._settings_keys = frozenset({"work_mode"})
    c.data = {"work_mode": "ZERO_EXPORT_TO_LOAD"}  # optimistic value from a write
    c.mark_config_dirty()
    data = _read_config(c, _Client(settings_error=api.DeyeApiError("status 500, error 540")))
    assert data["work_mode"] == "ZERO_EXPORT_TO_LOAD"  # not the cache's SELLING_FIRST


def test_cloud_cache_still_used_when_the_registers_are_not_reported(monkeypatch):
    c = _make()
    now = [1000.0]
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: now[0])
    client = _Client(settings={})  # a model that does not answer with these registers
    c.data = _read_config(c, client)
    assert c.data["work_mode"] == "SELLING_FIRST"
    client.system = {"work_mode": "ZERO_EXPORT_TO_CT"}
    now[0] += 900
    assert _read_config(c, client)["work_mode"] == "ZERO_EXPORT_TO_CT"


def test_carry_forward_fills_missing_config():
    c = _make()
    c.data = {"work_mode": "SELLING_FIRST", "max_sell_power": 8000,
              "charge_start": "11:05", "charge_soc": 100, "discharge_soc": 6}
    fresh = {"battery_soc": 92}  # telemetry only, no config keys
    c._carry_forward_config(fresh)
    assert fresh["work_mode"] == "SELLING_FIRST"
    assert fresh["max_sell_power"] == 8000
    assert fresh["discharge_soc"] == 6
    assert fresh["battery_soc"] == 92  # telemetry untouched


def test_carry_forward_does_not_overwrite_fresh_values():
    c = _make()
    c.data = {"work_mode": "ZERO_EXPORT_TO_CT"}
    fresh = {"work_mode": "SELLING_FIRST"}  # just read from cloud
    c._carry_forward_config(fresh)
    assert fresh["work_mode"] == "SELLING_FIRST"  # not clobbered by stale value


def test_first_refresh_defers_the_settings_command(monkeypatch):
    c = _make()
    c.data = None  # first refresh: setup must not wait for a command through the logger
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: 1000.0)
    client = _Client()
    _read_config(c, client)
    assert "settings" not in client.calls
    assert c._settings_due() is True  # left for async_read_settings_now


def test_background_settings_read_merges_into_data(monkeypatch):
    c = _make()
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: 1000.0)
    c.data = {"battery_soc": 50}
    c.hass = _Hass()
    c.client = _Client(settings={"solar_sell": True})

    async def run():
        c.start_settings_read()
        assert c._settings_due() is False  # running: not started twice
        await asyncio.gather(*c.hass.tasks)
    asyncio.run(run())
    assert c.data == {"battery_soc": 50, "solar_sell": True}
    assert c._settings_due() is False


def test_poll_does_not_wait_for_the_register_read(monkeypatch):
    # Regression: the command (up to ORDER_DEADLINE) used to run inside the refresh.
    c = _make()
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: 1000.0)
    c.hass = _Hass()
    gate = []

    class _Slow(_Client):
        async def read_settings(self):
            await asyncio.sleep(3600)

    c.client = _Slow()

    async def poll():
        await asyncio.wait_for(c._read_config({}), 1)  # returns although settings hang
        gate.append("done")
        for t in c.hass.tasks:
            t.cancel()
    asyncio.run(poll())
    assert gate == ["done"]


def test_profile_without_register_map_never_sends_the_command(monkeypatch):
    c = _make()
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: 1000.0)
    client = _Client()
    client.profile = profiles.THREE_PHASE_HYBRID
    c.client = client
    c.mark_config_dirty()
    assert c._settings_due() is False
    _read_config(c, client)
    assert "settings" not in client.calls


def test_carry_forward_noop_when_no_prior_data():
    c = _make()
    c.data = None
    fresh = {"battery_soc": 50}
    c._carry_forward_config(fresh)
    assert fresh == {"battery_soc": 50}
