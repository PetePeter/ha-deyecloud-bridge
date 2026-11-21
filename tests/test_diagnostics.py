"""Diagnostics redaction."""
import importlib
import sys
import types

sys.modules.setdefault("homeassistant.components", types.ModuleType("homeassistant.components"))
diagnostics = importlib.import_module("deyecloud.diagnostics")


def test_redaction_is_case_insensitive_and_covers_data_list_items():
    out = diagnostics.redact({
        "device_sn": "2401", "DeviceSN": "2401", "serialNumber": "x",
        "api": {"device_latest": {"deviceDataList": [{"deviceSn": "2401", "dataList": [
            {"key": "SN", "value": "2401"}, {"key": "SOC", "value": "55"}]}]},
            "station": {"locationLat": 1.2, "Address": "street", "name": "Home"}},
    })
    flat = repr(out)
    assert "2401" not in flat and "street" not in flat and "1.2" not in flat
    assert {"key": "SOC", "value": "55"} in out["api"]["device_latest"]["deviceDataList"][0]["dataList"]
    assert out["api"]["station"]["name"] == "Home"
