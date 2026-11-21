"""Per-model profiles: which /device/latest key backs each value, and model limits.

A profile is pinned in the config entry (detected once, overridable in the options),
so a value never silently switches source between polls.
"""
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Callable, Mapping

# Values every model reports under the same /device/latest key.
_COMMON = {
    "pv1_power":               "DCPowerPV1",
    "pv2_power":               "DCPowerPV2",
    "pv1_voltage":             "DCVoltagePV1",
    "pv2_voltage":             "DCVoltagePV2",
    "pv1_current":             "DCCurrentPV1",
    "pv2_current":             "DCCurrentPV2",
    "house_load":              "TotalConsumptionPower",
    "grid_power":              "TotalGridPower",
    "ups_power":               "UPSLoadPower",
    "battery_power":           "BatteryPower",
    "battery_current":         "BatteryCurrent",
    "battery_soc":             "SOC",
    "battery_voltage":         "BatteryVoltage",
    "inverter_temp":           "AC Temperature",
    "dc_temp":                 "DC Temperature",
    "daily_consumption":       "DailyConsumption",
    "daily_grid_export":       "DailyGridFeedIn",
    "daily_battery_charge":    "DailyChargingEnergy",
    "daily_battery_discharge": "DailyDischargingEnergy",
    "total_consumption":       "CumulativeConsumption",
    "total_battery_charge":    "TotalChargeEnergy",
    "total_battery_discharge": "TotalDischargeEnergy",
    "grid_frequency":          "GridFrequency",
    "grid_reactive_power":     "GridTotalReactivePower",
    "inverter_voltage":        "ACVoltageRUA",
    "inverter_current":        "ACCurrentRUA",
    "inverter_frequency":      "ACOutputFrequencyR",
    "power_factor":            "PowerFactor",
    "rated_power":             "RatedPower",
    "bms_voltage":             "BMSVoltage",
    "bms_current":             "BMSCurrent",
    "bms_temperature":         "BMSTemperature",
    "bms_soc":                 "BMSSOC",
    "bms_charge_voltage":      "BMSChargeVoltage",
    "bms_charge_current_limit":    "ChargeCurrentLimit",
    "bms_discharge_current_limit": "DischargeCurrentLimit",
}

# Text values (not parsed as numbers).
TEXT_TELEMETRY = MappingProxyType({
    "grid_relay_status": "GridRelayStatus",
    "firmware_main":     "MAIN",
    "firmware_hmi":      "HMI",
})

# ── Live register decoding (/strategy/dynamicControl/read) ──────────────────

WORK_MODE_BY_REGISTER = {0: "SELLING_FIRST", 1: "ZERO_EXPORT_TO_LOAD", 2: "ZERO_EXPORT_TO_CT"}


def _work_mode(v: int):
    return WORK_MODE_BY_REGISTER.get(v)


def _tou_enabled(v: int) -> bool:
    return bool(v & 1)


@dataclass(frozen=True)
class Profile:
    id: str
    label: str
    phases: int
    # value key -> the ONE /device/latest key it is read from
    telemetry: Mapping[str, str]
    # register (hex address) -> (setting key, decoder). Empty: the model has no known
    # register map, so the live settings read (a command through the logger) is skipped.
    registers: Mapping[str, tuple[str, Callable[[int], object]]] = field(
        default_factory=lambda: MappingProxyType({}))
    battery_current_max: int = 120  # A, bound of the battery current numbers


THREE_PHASE_HYBRID = Profile(
    id="three_phase_hybrid",
    label="Three-phase hybrid (SG0xLP3 / HP3)",
    phases=3,
    telemetry=MappingProxyType({
        **_COMMON,
        "solar_power":       "TotalSolarPower",
        "battery_temp":      "Temperature- Battery",
        "daily_solar":       "DailyActiveProduction",
        # No daily import key: the Grid Import Today sensor derives it from the total.
        "total_solar":       "TotalActiveProduction",
        "total_grid_import": "TotalEnergyBuy",
        "total_grid_export": "TotalEnergySell",
        "grid_voltage_l1":   "GridVoltageL1",
        "grid_voltage_l2":   "GridVoltageL2",
        "grid_voltage_l3":   "GridVoltageL3",
        "grid_current":      "GridCurrentL1",
        "load_voltage":      "LoadVoltageL1",
        "inverter_power_l1": "InverterOutputPowerL1",
        "inverter_power_l2": "InverterOutputPowerL2",
        "inverter_power_l3": "InverterOutputPowerL3",
    }),
    battery_current_max=240,
)

SINGLE_PHASE_LP1 = Profile(
    id="single_phase_lp1",
    label="Single-phase hybrid (SG0xLP1)",
    phases=1,
    telemetry=MappingProxyType({
        **_COMMON,
        "solar_power":       "TotalDCInputPower",  # TotalSolarPower stays 0 on LP1
        "battery_temp":      "BMSTemperature",
        "daily_solar":       "PVDailyPowerGenerationActive",
        "daily_grid_import": "DailyEnergyPurchased",
        "total_solar":       "PVCumulativePowerGenerationActive",
        "total_grid_import": "CumulativeEnergyPurchased",
        "total_grid_export": "CumulativeGridFeedIn",
        "grid_voltage_l1":   "GridVoltageL1L2",
        "grid_current":      "GridCurrentL1L2",
        "load_voltage":      "LoadVoltageL1L2",
        "inverter_power_l1": "InverterOutputPowerL1L2",
    }),
    registers=MappingProxyType({
        "00F4": ("work_mode", _work_mode),
        "00F8": ("time_of_use", _tou_enabled),
        "00E6": ("grid_charge_current", int),
        "00D2": ("max_charge_current", int),
        "00D3": ("max_discharge_current", int),
        "00F5": ("max_sell_power", int),
        "0035": ("max_solar_power", int),
        "00E8": ("grid_charge", bool),
        "00F7": ("solar_sell", bool),
    }),
    battery_current_max=120,
)

PROFILES: dict[str, Profile] = {p.id: p for p in (THREE_PHASE_HYBRID, SINGLE_PHASE_LP1)}
DEFAULT_PROFILE = THREE_PHASE_HYBRID

_LP1_MARKERS = {"GridVoltageL1L2", "InverterOutputPowerL1L2", "LoadVoltageL1L2", "GridCurrentL1L2"}
_THREE_PHASE_MARKERS = {"GridVoltageL2", "GridVoltageL3", "InverterOutputPowerL2", "InverterOutputPowerL3"}


def detect_profile(keys) -> Profile:
    """Fingerprint a model from the key set of one /device/latest answer."""
    keys = set(keys)
    if keys & _LP1_MARKERS:
        return SINGLE_PHASE_LP1
    if keys & _THREE_PHASE_MARKERS:
        return THREE_PHASE_HYBRID
    if "TotalDCInputPower" in keys:
        return SINGLE_PHASE_LP1
    return DEFAULT_PROFILE


def get_profile(profile_id: str | None) -> Profile:
    return PROFILES.get(profile_id or "", DEFAULT_PROFILE)


def decode_registers(profile: Profile, registers: dict) -> dict:
    """Live register answer -> setting values, for the registers this profile maps."""
    regs = {str(k).upper().zfill(4): v for k, v in (registers or {}).items()}
    out = {}
    for addr, (key, decode) in profile.registers.items():
        try:
            value = decode(int(float(regs[addr])))
        except (KeyError, TypeError, ValueError):
            continue
        if value is not None:
            out[key] = value
    return out
