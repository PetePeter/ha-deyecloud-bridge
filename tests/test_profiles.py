"""Profile detection and per-profile telemetry mapping in DeyeCloudClient.read()."""
import importlib

import pytest

api = importlib.import_module("deyecloud.api")
profiles = importlib.import_module("deyecloud.profiles")

# Key sets as /device/latest reports them (trimmed).
LP1_KEYS = {
    "TotalSolarPower": "0", "TotalDCInputPower": "2450", "CumulativeEnergyPurchased": "812.3",
    "CumulativeGridFeedIn": "15.1", "GridVoltageL1L2": "231.4", "InverterOutputPowerL1L2": "1180",
    "PVDailyPowerGenerationActive": "9.8", "PVCumulativePowerGenerationActive": "1544",
    "BMSTemperature": "21", "DailyEnergyPurchased": "3.2", "SOC": "64",
}
THREE_PHASE_KEYS = {
    "TotalSolarPower": "3000", "TotalEnergyBuy": "120.5", "TotalEnergySell": "40",
    "GridVoltageL1": "230", "GridVoltageL2": "231", "GridVoltageL3": "229",
    "InverterOutputPowerL1": "900", "InverterOutputPowerL2": "910", "InverterOutputPowerL3": "905",
    "Temperature- Battery": "19", "DailyActiveProduction": "11.5", "TotalActiveProduction": "5000",
    "CumulativeEnergyPurchased": "999",  # must NOT be read on three-phase: one key per value
}


@pytest.mark.parametrize("keys, expected", [
    (LP1_KEYS, profiles.SINGLE_PHASE_LP1),
    (THREE_PHASE_KEYS, profiles.THREE_PHASE_HYBRID),
    ({"TotalDCInputPower": "1"}, profiles.SINGLE_PHASE_LP1),
    ({"TotalDCInputPower": "1", "GridVoltageL3": "230"}, profiles.THREE_PHASE_HYBRID),
    ({"SOC": "50"}, profiles.THREE_PHASE_HYBRID),  # unknown: master's three-phase default
    (set(), profiles.THREE_PHASE_HYBRID),
])
def test_detect_profile(keys, expected):
    assert profiles.detect_profile(keys) is expected


def _client(data: dict, profile):
    c = api.DeyeCloudClient("id", "secret", "e", "p", device_sn="SN1", profile=profile)
    c._post = lambda path, payload, auth=True: {
        "success": True,
        "deviceDataList": [{"dataList": [{"key": k, "value": v} for k, v in data.items()]}],
    }
    return c


def test_three_phase_read():
    r = _client(THREE_PHASE_KEYS, profiles.THREE_PHASE_HYBRID).read()
    assert r["solar_power"] == 3000.0
    assert r["total_grid_import"] == 120.5  # TotalEnergyBuy, not CumulativeEnergyPurchased
    assert r["total_grid_export"] == 40.0
    assert (r["grid_voltage_l1"], r["grid_voltage_l2"], r["grid_voltage_l3"]) == (230.0, 231.0, 229.0)
    assert (r["inverter_power_l1"], r["inverter_power_l2"], r["inverter_power_l3"]) == (900.0, 910.0, 905.0)
    assert r["battery_temp"] == 19.0
    assert "daily_grid_import" not in r  # derived by the sensor on three-phase


def test_lp1_read():
    r = _client(LP1_KEYS, profiles.SINGLE_PHASE_LP1).read()
    assert r["solar_power"] == 2450.0  # TotalSolarPower (0) is ignored
    assert r["total_grid_import"] == 812.3
    assert r["total_grid_export"] == 15.1
    assert r["grid_voltage_l1"] == 231.4
    assert r["inverter_power_l1"] == 1180.0
    assert r["daily_solar"] == 9.8
    assert r["total_solar"] == 1544.0
    assert r["battery_temp"] == 21.0
    assert r["daily_grid_import"] == 3.2
    assert "inverter_power_l2" not in r and "grid_voltage_l3" not in r


def test_no_fallback_to_another_models_key():
    # A three-phase key set read with the LP1 profile: values are None, not borrowed.
    r = _client(THREE_PHASE_KEYS, profiles.SINGLE_PHASE_LP1).read()
    assert r["solar_power"] is None
    assert r["grid_voltage_l1"] is None
    assert r["total_grid_export"] is None


def test_missing_or_bad_values_are_none():
    r = _client({"TotalDCInputPower": "n/a", "MAIN": " 1.2 "}, profiles.SINGLE_PHASE_LP1).read()
    assert r["solar_power"] is None
    assert r["total_grid_import"] is None
    assert r["firmware_main"] == "1.2"
    assert r["firmware_hmi"] is None


def test_decode_registers_lp1():
    regs = {"f4": "2", "00F8": "255", "00E6": "40", "00E8": "1", "00F7": "0", "00F5": "6000.0"}
    assert profiles.decode_registers(profiles.SINGLE_PHASE_LP1, regs) == {
        "work_mode": "ZERO_EXPORT_TO_CT", "time_of_use": True, "grid_charge_current": 40,
        "grid_charge": True, "solar_sell": False, "max_sell_power": 6000,
    }


def test_three_phase_has_no_register_map():
    assert profiles.decode_registers(profiles.THREE_PHASE_HYBRID, {"00F4": "2"}) == {}
