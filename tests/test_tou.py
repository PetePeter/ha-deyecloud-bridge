"""TOU schedule: validation, power semantics, padding and single-value edits."""
import asyncio
import importlib

import pytest

api = importlib.import_module("deyecloud.api")
settings = importlib.import_module("deyecloud.settings")


class _OrderRecorder(api.DeyeCloudClient):
    """Real client; only the command transport is replaced."""

    def __init__(self):
        super().__init__("id", "secret", "e", "p", device_sn="SN1", rated_power=8000)
        self.orders = []

    async def _order(self, path, payload):
        self.orders.append((path, payload))
        return {"status": 666}


def _write(slots):
    c = _OrderRecorder()
    asyncio.run(c.set_tou_slots(slots))
    return c.orders[-1][1]["timeUseSettingItems"]


def test_power_none_is_rated_but_zero_stays_zero():
    items = _write([{"time": "00:00", "soc": 20}, {"time": "02:00", "soc": 90, "power": 0}])
    assert [i["power"] for i in items[:2]] == [8000, 0]


def test_short_schedule_is_padded_with_exact_copies_of_the_last_slot():
    items = _write([{"time": "00:00", "soc": 20},
                    {"time": "2230", "grid_charge": True, "soc": 90, "power": 3000}])
    assert len(items) == 6
    last = {"time": "22:30", "enableGridCharge": True, "enableGeneration": False,
            "power": 3000, "soc": 90}
    assert items[1:] == [last] * 5


def test_repeated_times_are_accepted():
    # LP1 user's nightly schedule: 22:30 repeated so grid charge runs on past midnight.
    slots = [{"time": t, "grid_charge": g, "soc": soc} for t, g, soc in [
        ("00:00", True, 55), ("00:00", True, 55), ("08:00", False, 15),
        ("22:30", True, 55), ("22:30", True, 55), ("22:30", True, 55)]]
    assert [i["time"] for i in _write(slots)] == [
        "00:00", "00:00", "08:00", "22:30", "22:30", "22:30"]


def test_trim_padding_drops_trailing_copies_and_legacy_midnight_filler():
    a = {"time": "00:00", "grid_charge": False, "generator": False, "soc": 10, "power": 1}
    b = {**a, "time": "22:30", "grid_charge": True}
    assert api.trim_padding([a, b, b, b]) == [a, b]
    assert api.trim_padding([a, a, b]) == [a, a, b]
    assert api.trim_padding([a, b, {**b, "time": "00:00", "grid_charge": False}]) == [a, b]


def test_times_snap_down_to_five_minutes():
    assert _write([{"time": "07:59", "soc": 10}])[0]["time"] == "07:55"


@pytest.mark.parametrize("slots, msg", [
    ([], "1 to 6"),
    ([{"time": f"0{i}:00", "soc": 10} for i in range(7)], "1 to 6"),
    ([{"time": "24:00", "soc": 10}], "HH:MM"),
    ([{"time": "7:00", "soc": 10}], "HH:MM"),
    ([{"time": "00:00", "soc": 101}], "soc"),
    ([{"time": "00:00", "soc": -1}], "soc"),
    ([{"time": "00:00", "soc": 10, "power": -5}], "power"),
    ([{"time": "05:00", "soc": 10}, {"time": "02:00", "soc": 10}], "ascending"),
])
def test_invalid_schedules_are_rejected_before_sending(slots, msg):
    c = _OrderRecorder()
    with pytest.raises(api.DeyeApiError, match=msg):
        asyncio.run(c.set_tou_slots(slots))
    assert c.orders == []


# A schedule as read_tou caches it: 4 real slots plus 2 padding slots.
CACHED = [
    {"time": "00:00", "grid_charge": False, "generator": False, "soc": 10, "power": 8000},
    {"time": "02:00", "grid_charge": True,  "generator": False, "soc": 100, "power": 5000},
    {"time": "06:00", "grid_charge": False, "generator": False, "soc": 10, "power": 8000},
    {"time": "17:00", "grid_charge": False, "generator": False, "soc": 40, "power": 0},
    {"time": "00:00", "grid_charge": False, "generator": False, "soc": 40, "power": 0},
    {"time": "00:00", "grid_charge": False, "generator": False, "soc": 40, "power": 0},
]


def _edit(key, value, data=None):
    c = _OrderRecorder()
    data = {"tou_slots": CACHED, **(data or {})}
    updates = asyncio.run(settings.SETTINGS[key].write(c, value, data))
    return c.orders[-1][1]["timeUseSettingItems"], updates


def test_charge_soc_edits_only_the_charge_slot():
    items, updates = _edit("charge_soc", 80)
    assert [i["soc"] for i in items[:4]] == [10, 80, 10, 40]
    assert [i["power"] for i in items[:4]] == [8000, 5000, 8000, 0]  # power 0 kept
    assert updates["tou_slots"][1]["soc"] == 80


def test_charge_start_and_end_edit_their_own_slot_times():
    items, _ = _edit("charge_start", "01:30")
    assert [i["time"] for i in items[:4]] == ["00:00", "01:30", "06:00", "17:00"]
    items, _ = _edit("charge_end", "07:00")
    assert [i["time"] for i in items[:4]] == ["00:00", "02:00", "07:00", "17:00"]


def test_discharge_soc_moves_only_slots_sharing_the_floor():
    items, _ = _edit("discharge_soc", 15)
    assert [i["soc"] for i in items[:4]] == [15, 100, 15, 40]  # the 17:00 slot (40) kept


def test_edit_that_breaks_the_order_is_rejected():
    with pytest.raises(api.DeyeApiError, match="ascending"):
        _edit("charge_end", "18:00")


def test_without_a_cached_schedule_the_three_window_schedule_is_written():
    c = _OrderRecorder()
    data = {"charge_start": "02:00", "charge_end": "05:00", "charge_soc": 90, "discharge_soc": 20}
    asyncio.run(settings.SETTINGS["charge_soc"].write(c, 70, data))
    items = c.orders[-1][1]["timeUseSettingItems"]
    assert [(i["time"], i["enableGridCharge"], i["soc"]) for i in items[:3]] == [
        ("00:00", False, 20), ("02:00", True, 70), ("05:00", False, 20)]


def test_peak_shaving_power_refuses_when_switch_state_unknown():
    c = _OrderRecorder()
    with pytest.raises(api.DeyeApiError, match="unknown"):
        asyncio.run(settings.SETTINGS["peak_shaving_power"].write(c, 3000, {}))
    asyncio.run(settings.SETTINGS["peak_shaving_power"].write(c, 3000, {"peak_shaving": True}))
    assert c.orders == [("/order/gridPeakShaving/control",
                         {"deviceSn": "SN1", "action": "on", "power": 3000})]


def test_decode_config_tolerates_null_max_sell_power():
    out = settings.decode_config(settings.SYSTEM, {"maxSellPower": None, "systemWorkMode": "SELLING_FIRST"})
    assert out["max_sell_power"] is None
    assert out["work_mode"] == "SELLING_FIRST"
