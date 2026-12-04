"""Deye Cloud API client — stdlib only, no external dependencies.

Reads are blocking (run them in an executor). Commands ("orders") are async: the
HTTP calls go through the injected executor, the waits are asyncio sleeps, and one
asyncio.Lock per client keeps a single command in flight per inverter.
"""
import asyncio
import hashlib
import http.client
import json
import re
import time
from typing import Awaitable, Callable
from urllib import request

from .const import SERVERS, DEFAULT_SERVER, TOKEN_TTL, DEFAULT_RATED_POWER, DAYS
from .profiles import DEFAULT_PROFILE, TEXT_TELEMETRY, Profile, decode_registers

# /order/{id} status values
ORDER_PENDING = (0, 100)
ORDER_SUCCESS = 666

ORDER_DEADLINE = 90       # seconds: whole command, busy retries included
ORDER_POLL = 2            # seconds between /order/{id} polls
BUSY_RETRIES = 3          # retries when the cloud says another command is still running
BUSY_WAIT = 10            # seconds between those retries

MAX_SLOTS = 6
# Charge window used when the schedule has none (read) or none is cached (write).
TOU_DEFAULTS = {"charge_start": "11:00", "charge_end": "14:00", "charge_soc": 100, "discharge_soc": 6}
_HHMM = re.compile(r"^([01]\d|2[0-3]):?([0-5]\d)(:00)?$")

Executor = Callable[..., Awaitable]


class DeyeApiError(Exception):
    pass


def _int(value, default=None):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


# ── TOU schedule helpers (pure) ──────────────────────────────────────────────

def normalize_time(value) -> str:
    """'HH:MM', 'HHMM' or 'HH:MM:00' -> 'HH:MM' snapped down to 5 minutes."""
    m = _HHMM.match(str(value).strip())
    if not m:
        raise DeyeApiError(f"time must be HH:MM, got {value!r}")
    return f"{m.group(1)}:{int(m.group(2)) // 5 * 5:02d}"


def trim_padding(slots: list[dict]) -> list[dict]:
    """Drop trailing filler slots — exact copies of the slot before (see set_tou_slots),
    or 00:00 slots after a later one (older padding). Slot 0 always stays."""
    slots = list(slots)
    while len(slots) > 1:
        last, prev = slots[-1], slots[-2]
        t_last, t_prev = normalize_time(last["time"]), normalize_time(prev["time"])
        if last == prev or (t_last == "00:00" and t_prev != "00:00"):
            slots.pop()
        else:
            break
    return slots


def validate_slots(slots: list[dict]) -> list[dict]:
    """Normalised copies of 1..6 slots; times non-decreasing (repeats allowed), soc 0-100, power >= 0."""
    if not 1 <= len(slots) <= MAX_SLOTS:
        raise DeyeApiError(f"A schedule needs 1 to {MAX_SLOTS} slots")
    out = []
    for s in slots:
        soc, power = _int(s.get("soc")), s.get("power")
        if soc is None or not 0 <= soc <= 100:
            raise DeyeApiError(f"slot soc must be 0-100, got {s.get('soc')!r}")
        if power is not None and (_int(power) is None or _int(power) < 0):
            raise DeyeApiError(f"slot power must be >= 0, got {power!r}")
        out.append({
            "time": normalize_time(s["time"]),
            "grid_charge": bool(s.get("grid_charge", False)),
            "generator": bool(s.get("generator", False)),
            "soc": soc,
            "power": None if power is None else _int(power),
        })
    times = [s["time"] for s in out]
    if any(a > b for a, b in zip(times, times[1:])):
        raise DeyeApiError(f"slot times must be ascending (5-min steps): {times}")
    return out


def effective_slots(slots: list[dict]) -> list[dict]:
    """The slots that actually run: padding trimmed and zero-length slots dropped (a slot
    whose time equals the next slot's runs for no time). Writing these back gives the
    same behaviour as the original schedule."""
    slots = trim_padding(slots)
    return [s for i, s in enumerate(slots)
            if i + 1 == len(slots) or normalize_time(s["time"]) != normalize_time(slots[i + 1]["time"])]


def charge_window(slots: list[dict]) -> tuple[int, int | None] | None:
    """(start, end) indexes of the grid-charge window in effective slots, or None.
    The schedule is cyclic (the last slot runs on into the first), so the window may wrap
    past midnight. end is the first non-charging slot after it — the floor — or None
    when every slot charges."""
    n = len(slots)
    charging = [bool(s.get("grid_charge")) for s in slots]
    if not any(charging):
        return None
    start = next((i for i in range(n) if charging[i] and not charging[i - 1]), 0)
    end = next(((start + k) % n for k in range(1, n) if not charging[(start + k) % n]), None)
    return start, end


def edit_schedule(slots: list[dict], key: str, value) -> list[dict] | None:
    """Change one charge-window value in a cached schedule, leaving the other slots as
    they are. None when the schedule has no grid-charge window to edit."""
    slots = [dict(s) for s in effective_slots(slots)]
    window = charge_window(slots)
    if key == "discharge_soc":
        # The floor is the SOC of the slot ending the window (slot 0 without a window);
        # every non-charging slot sharing it moves with it.
        if window is not None and window[1] is None:
            return None
        floor = slots[0 if window is None else window[1]]["soc"]
        for s in slots:
            if not s.get("grid_charge") and s["soc"] == floor:
                s["soc"] = int(value)
        return slots
    if window is None:
        return None
    start, end = window
    if key == "charge_soc":
        # Every slot of the window (it may wrap past midnight into slot 0).
        i = start
        while slots[i].get("grid_charge"):
            slots[i]["soc"] = int(value)
            i = (i + 1) % len(slots)
            if i == start:
                break
    elif key == "charge_start":
        slots[start]["time"] = value
    elif key == "charge_end":
        if end is not None:
            slots[end]["time"] = value
        elif len(slots) < MAX_SLOTS:
            slots.append({**slots[0], "time": value, "grid_charge": False})
        else:
            return None
    else:
        raise ValueError(key)
    return slots


async def _to_thread(func, *args):
    return await asyncio.to_thread(func, *args)


class DeyeCloudClient:
    def __init__(self, app_id, app_secret, email, password, device_sn="",
                 rated_power=DEFAULT_RATED_POWER, server=DEFAULT_SERVER,
                 profile: Profile = DEFAULT_PROFILE, executor: Executor = _to_thread):
        self._app_id       = app_id
        self._app_secret   = app_secret
        self._email        = email
        self._password     = password
        self.device_sn     = device_sn
        self.rated_power   = int(rated_power)
        self.profile       = profile
        self._base_url     = SERVERS.get(server, SERVERS[DEFAULT_SERVER])
        self._token        = None
        self._token_expires = 0
        self._run          = executor  # runs a blocking call off the event loop
        # The cloud runs one command per inverter at a time: serialize ours.
        self._order_lock   = asyncio.Lock()
        self.last_settings_order: dict | None = None  # raw answer, for diagnostics

    # ── HTTP ──────────────────────────────────────────────────────────────────

    def _http(self, method, path, payload=None, auth=True):
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["Authorization"] = f"bearer {self._get_token()}"
        req = request.Request(
            f"{self._base_url}{path}",
            data=json.dumps(payload).encode() if payload is not None else None,
            headers=headers,
            method=method,
        )
        try:
            with request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode())
        except (OSError, http.client.HTTPException, ValueError) as e:
            # URLError and TimeoutError are OSErrors; ValueError covers a non-JSON body.
            raise DeyeApiError(f"Network error on {path}: {e!r}") from e

    def _post(self, path, payload, auth=True):
        return self._http("POST", path, payload, auth)

    def _get(self, path):
        return self._http("GET", path)

    async def _order(self, path: str, payload: dict) -> dict:
        """Send a command and wait until the inverter confirms it (status 666)."""
        async with self._order_lock:
            deadline = time.monotonic() + ORDER_DEADLINE
            for attempt in range(BUSY_RETRIES + 1):
                resp = await self._run(self._post, path, payload)
                if resp.get("success"):
                    break
                msg = str(resp.get("msg") or resp)
                if ("concurrent" in msg and attempt < BUSY_RETRIES
                        and time.monotonic() + BUSY_WAIT < deadline):
                    await asyncio.sleep(BUSY_WAIT)
                    continue
                raise DeyeApiError(f"{path} rejected: {msg}")
            order_id = resp.get("orderId")
            if not order_id:
                return resp  # applied synchronously
            order: dict = {}
            while time.monotonic() < deadline:
                await asyncio.sleep(ORDER_POLL)
                try:
                    order = await self._run(self._get, f"/order/{order_id}")
                except DeyeApiError:
                    continue  # one failed poll is not a failed command: keep polling
                status = order.get("status")
                if status == ORDER_SUCCESS:
                    return order
                # None: a non-success reply or the order not visible yet — still pending.
                if status is not None and status not in ORDER_PENDING:
                    raise DeyeApiError(
                        f"{path} failed on the inverter: status {status}, error {order.get('error')}"
                    )
            raise DeyeApiError(
                f"{path} not confirmed within {ORDER_DEADLINE} s (last status {order.get('status')})"
            )

    # ── Auth ──────────────────────────────────────────────────────────────────

    def _get_token(self):
        if self._token and time.time() < self._token_expires - 60:
            return self._token
        pwd_hash = hashlib.sha256(self._password.encode()).hexdigest()
        resp = self._post(
            f"/account/token?appId={self._app_id}",
            {"appSecret": self._app_secret, "email": self._email,
             "password": pwd_hash, "companyId": "0"},
            auth=False,
        )
        if not resp.get("success"):
            raise DeyeApiError(f"Auth failed: {resp.get('msg')}")
        self._token = resp["accessToken"]
        self._token_expires = time.time() + TOKEN_TTL
        return self._token

    # ── Discovery ─────────────────────────────────────────────────────────────

    def list_stations(self) -> list[dict]:
        resp = self._post("/station/list", {"page": 1, "size": 100})
        if not resp.get("success"):
            raise DeyeApiError(f"Station list failed: {resp.get('msg')}")
        stations = resp.get("stationList") or resp.get("infos") or []
        return [
            {"id": str(s.get("id") or s.get("stationId", "")),
             "name": s.get("name") or s.get("stationName") or str(s.get("id", ""))}
            for s in stations
        ]

    def list_devices(self, station_id: str) -> list[dict]:
        resp = self._post("/station/device", {"page": 1, "size": 100,
                                               "stationIds": [station_id]})
        if not resp.get("success"):
            raise DeyeApiError(f"Device list failed: {resp.get('msg')}")
        devices = (resp.get("deviceListItems")
                   or resp.get("infos")
                   or resp.get("deviceList")
                   or [])
        return [
            {"sn":   d.get("deviceSn") or d.get("sn", ""),
             "name": d.get("deviceName") or d.get("name") or d.get("deviceSn", "")}
            for d in devices
        ]

    # ── Read ──────────────────────────────────────────────────────────────────

    def read_raw(self) -> dict:
        """/device/latest as {key: value} (also used to detect the profile)."""
        resp = self._post("/device/latest", {"deviceList": [self.device_sn]})
        if not resp.get("success"):
            raise DeyeApiError(f"Read failed: {resp.get('msg')}")
        try:
            data_list = resp["deviceDataList"][0]["dataList"]
        except (KeyError, IndexError, TypeError) as e:
            raise DeyeApiError(f"Read failed: unexpected answer {e!r}") from e
        return {d["key"]: d["value"] for d in data_list if d.get("key")}

    def read(self) -> dict:
        """Telemetry (/device/latest) mapped through the profile — polled every cycle.

        A key this model does not report (or a bad value) is None, not 0: a fake 0
        would look like a counter reset to the TOTAL_INCREASING energy sensors."""
        raw = self.read_raw()
        result: dict = {}
        for key, src in self.profile.telemetry.items():
            try:
                result[key] = float(raw[src])
            except (KeyError, ValueError, TypeError):
                result[key] = None
        for key, src in TEXT_TELEMETRY.items():
            result[key] = str(raw[src]).strip() if src in raw else None
        return result

    def read_config(self, path: str) -> dict:
        """Raw answer of a /config/* read (system, battery)."""
        resp = self._post(path, {"deviceSn": self.device_sn})
        if not resp.get("success"):
            raise DeyeApiError(f"{path} read failed: {resp.get('msg')}")
        return resp

    async def read_settings(self) -> dict:
        """Live register settings via /strategy/dynamicControl/read — a command through
        the logger, so only for profiles with a known register map."""
        if not self.profile.registers:
            return {}
        order = await self._order("/strategy/dynamicControl/read", {"deviceSn": self.device_sn})
        self.last_settings_order = order
        registers = order.get("analysisResult")
        if isinstance(registers, str):
            try:
                registers = json.loads(registers)
            except ValueError:
                registers = {}
        return decode_registers(self.profile, registers if isinstance(registers, dict) else {})

    def read_tou(self) -> dict:
        """Read TOU config: the active charge window plus the full schedule."""
        resp = self.read_config("/config/tou")
        items = resp.get("timeUseSettingItems") or []

        def fmt(hhmm) -> str:
            hhmm = str(hhmm).replace(":", "")[:4].zfill(4)
            return f"{hhmm[:2]}:{hhmm[2:]}"

        schedule = {
            "tou_enabled": resp.get("touAction") == "on",
            "tou_slots": [
                {"time": fmt(s.get("time", "0000")),
                 "grid_charge": bool(s.get("enableGridCharge")),
                 "generator": bool(s.get("enableGeneration")),
                 "soc": _int(s.get("soc"), 0),
                 "power": _int(s.get("power"))}
                for s in items
            ],
        }

        slots = effective_slots(schedule["tou_slots"]) if items else []
        window = charge_window(slots) if slots else None
        if window is not None and window[1] is not None:
            start, end = window
            return {
                **schedule,
                "charge_start":  slots[start]["time"],
                "charge_end":    slots[end]["time"],
                "charge_soc":    slots[start]["soc"],
                "discharge_soc": slots[end]["soc"],
            }

        return {**schedule, **TOU_DEFAULTS}

    def read_alerts(self, days: int = 7) -> dict:
        """Inverter alerts of the last `days` days (/device/alertList, max 30 days)."""
        now = int(time.time())
        resp = self._post("/device/alertList", {
            "deviceSn": self.device_sn,
            "startTimestamp": now - days * 86400,
            "endTimestamp": now,
            "page": 1,
            "size": 50,
        })
        if not resp.get("success"):
            raise DeyeApiError(f"Read alerts failed: {resp.get('msg')}")
        alerts = sorted(resp.get("alertList") or [],
                        key=lambda a: a.get("alertStartTime") or 0, reverse=True)
        return {
            "active_alerts": sum(1 for a in alerts if a.get("status") == 1),
            "recent_alerts": [
                {k: a.get(k) for k in ("alertName", "level", "status", "alertStartTime",
                                       "alertEndTime", "description", "reason", "solution")}
                for a in alerts[:10]
            ],
        }

    # ── Control (async: each is a confirmed command) ─────────────────────────

    async def set_work_mode(self, mode: str) -> None:
        await self._order("/order/sys/workMode/update",
                          {"deviceSn": self.device_sn, "workMode": mode})

    async def set_energy_pattern(self, pattern: str) -> None:
        """pattern: BATTERY_FIRST or LOAD_FIRST."""
        await self._order("/order/sys/energyPattern/update",
                          {"deviceSn": self.device_sn, "energyPattern": pattern})

    async def set_power(self, power_type: str, power_w: int) -> None:
        """power_type: MAX_SELL_POWER, MAX_SOLAR_POWER or ZERO_EXPORT_POWER."""
        await self._order("/order/sys/power/update", {
            "deviceSn":  self.device_sn,
            "powerType": power_type,
            "value":     int(power_w),
        })

    async def set_solar_sell(self, on: bool) -> None:
        await self._order("/order/sys/solarSell/control",
                          {"deviceSn": self.device_sn, "action": "on" if on else "off"})

    async def set_time_of_use(self, on: bool) -> None:
        """TOU schedule on (every day) or off; the slots themselves are kept.
        'days' must be sent explicitly: without it an LP1 inverter ends up with TOU
        enabled but no active day (register 00F8 = 1 instead of 255)."""
        payload = {"deviceSn": self.device_sn, "action": "on" if on else "off"}
        if on:
            payload["days"] = list(DAYS)
        await self._order("/order/sys/tou/switch", payload)

    async def set_grid_peak_shaving(self, on: bool, power_w: int | None = None) -> None:
        """Cap grid import at power_w (PV and battery cover the rest). Power kept if omitted."""
        payload = {"deviceSn": self.device_sn, "action": "on" if on else "off"}
        if power_w is not None:
            payload["power"] = int(power_w)
        await self._order("/order/gridPeakShaving/control", payload)

    async def set_battery_param(self, param_type: str, value: int) -> None:
        """param_type: MAX_CHARGE_CURRENT, MAX_DISCHARGE_CURRENT, GRID_CHARGE_AMPERE, BATT_LOW."""
        await self._order("/order/battery/parameter/update", {
            "deviceSn":     self.device_sn,
            "paramterType": param_type,  # sic, the Deye API spells it this way
            "value":        int(value),
        })

    async def set_battery_mode(self, mode_type: str, on: bool) -> None:
        """mode_type: GRID_CHARGE or GEN_CHARGE (the inverter's master enable switches)."""
        await self._order("/order/battery/modeControl", {
            "deviceSn":        self.device_sn,
            "batteryModeType": mode_type,
            "action":          "on" if on else "off",
        })

    async def set_tou_slots(self, slots: list[dict]) -> None:
        """Write the whole schedule: 1 to 6 slots of {time, grid_charge, generator?, soc,
        power?}. A slot runs from its time to the next slot's time. The inverter always
        takes 6 slots, so a shorter schedule is padded with exact copies of the last slot:
        only slot 6 wraps into slot 1, so the last slot runs on until the first slot's
        time (00:00 copies would end it at midnight). Repeated times are allowed. A missing power is the rated power; 0 stays 0."""
        items = [
            {"time": s["time"],
             "enableGridCharge": s["grid_charge"],
             "enableGeneration": s["generator"],
             "power": self.rated_power if s["power"] is None else s["power"],
             "soc": s["soc"]}
            for s in validate_slots(slots)
        ]
        while len(items) < MAX_SLOTS:
            items.append(dict(items[-1]))
        await self._order("/order/sys/tou/update",
                          {"deviceSn": self.device_sn, "timeUseSettingItems": items})

    async def set_tou(self, charge_start: str, charge_end: str,
                      charge_soc: int, discharge_soc: int) -> None:
        """Simple 3-window TOU: grid charge from start to end, floor SOC otherwise."""
        await self.set_tou_slots([
            {"time": "00:00",      "grid_charge": False, "soc": discharge_soc},
            {"time": charge_start, "grid_charge": True,  "soc": charge_soc},
            {"time": charge_end,   "grid_charge": False, "soc": discharge_soc},
        ])
