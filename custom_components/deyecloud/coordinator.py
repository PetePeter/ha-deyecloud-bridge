import asyncio
import logging
import time

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import DeyeCloudClient, DeyeApiError
from .const import (
    DOMAIN, CONFIG_READ_INTERVAL, SETTINGS_READ_INTERVAL, SETTINGS_RETRY_INTERVAL,
)
from .settings import BATTERY, CONFIG_KEYS, SETTINGS, SYSTEM, decode_config

_LOGGER = logging.getLogger(__name__)


class DeyeCoordinator(DataUpdateCoordinator):
    """Polls telemetry every cycle; work mode + TOU only every CONFIG_READ_INTERVAL
    (or immediately after an HA-side change, via mark_config_dirty). The live
    register read is a command through the logger (up to ORDER_DEADLINE), so it runs
    as a background task on its own, much longer interval: after start, after an
    HA-side change and every SETTINGS_READ_INTERVAL — only for profiles with a
    register map. It never holds up a telemetry refresh."""

    def __init__(self, hass, client: DeyeCloudClient,
                 config_interval: int = CONFIG_READ_INTERVAL,
                 settings_interval: int = SETTINGS_READ_INTERVAL,
                 settings_retry: int = SETTINGS_RETRY_INTERVAL):
        # update_interval is left unset — refreshes are driven by a clock-aligned
        # time trigger registered in __init__.py so polls land on the 5-min marks.
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=None)
        self.client = client
        self._config_interval = config_interval
        self._settings_interval = settings_interval
        self._settings_retry = settings_retry
        self._last_config_read = 0.0
        self._next_settings_read = 0.0
        self._config_dirty = False
        self._settings_dirty = False
        self._settings_busy = False
        self._settings_keys = frozenset()  # keys the last live register read returned
        self._config_gen = 0  # bumped by every HA-side write
        self._failing: set[str] = set()  # reads in a failure streak (warned once)
        # Held from reading the cached data to the optimistic update of a write, so a
        # second edit (TOU slots, peak shaving) builds on the first, not on stale data.
        self._write_lock = asyncio.Lock()

    @property
    def profile(self):
        return self.client.profile

    def mark_config_dirty(self) -> None:
        """Force a config re-read, live registers included, on the next telemetry poll."""
        self._config_dirty = True
        self._settings_dirty = True
        self._config_gen += 1

    def _config_due(self) -> bool:
        if self._config_dirty or self._last_config_read == 0.0:
            return True
        return (time.monotonic() - self._last_config_read) >= self._config_interval

    def _settings_due(self) -> bool:
        if not self.client.profile.registers or self._settings_busy:
            return False
        return self._settings_dirty or time.monotonic() >= self._next_settings_read

    def _failed(self, what: str, err: Exception) -> None:
        if what in self._failing:
            _LOGGER.debug("%s read still failing: %s", what, err)
        else:
            self._failing.add(what)
            _LOGGER.warning("%s read failed (keeping the last values): %s", what, err)

    def _succeeded(self, what: str) -> None:
        if what in self._failing:
            self._failing.discard(what)
            _LOGGER.info("%s read works again", what)

    async def _read(self, what: str, func, *args) -> dict | None:
        """One non-fatal blocking read in the executor; None if it failed."""
        try:
            result = await self.hass.async_add_executor_job(func, *args)
        except DeyeApiError as e:
            self._failed(what, e)
            return None
        self._succeeded(what)
        return result

    async def _async_update_data(self) -> dict:
        try:
            data = await self.hass.async_add_executor_job(self.client.read)
        except DeyeApiError as e:
            raise UpdateFailed(str(e)) from e

        if self._config_due():
            await self._read_config(data)
        else:
            self._carry_forward_config(data)

        return data

    def start_settings_read(self) -> None:
        """Start the live register read in the background, if due and not running."""
        if not self._settings_due():
            return
        self._settings_busy = True
        self.hass.async_create_background_task(
            self._async_read_settings(), f"{DOMAIN} settings read"
        )

    async def _async_read_settings(self) -> None:
        gen = self._config_gen
        try:
            settings = await self.client.read_settings()
        except DeyeApiError as e:
            settings = None
            self._next_settings_read = time.monotonic() + self._settings_retry
            self._failed("Settings", e)
        finally:
            self._settings_busy = False
        if gen != self._config_gen:
            return  # a write landed meanwhile: stay dirty, read again on the next poll
        self._settings_dirty = False
        if settings is None:
            return
        self._succeeded("Settings")
        self._settings_keys = frozenset(settings)
        self._next_settings_read = time.monotonic() + self._settings_interval
        if self.data is not None:
            self.async_set_updated_data({**self.data, **settings})

    async def async_write_setting(self, key: str, value) -> None:
        """Write one registry setting; optimistic update, then a config re-read."""
        async with self._write_lock:
            try:
                extra = await SETTINGS[key].write(self.client, value, self.data or {})
                # Merge into the data as it is now: the command can take up to a minute.
                self.async_set_updated_data({**(self.data or {}), key: value, **(extra or {})})
            finally:
                # Re-read either way: an unconfirmed command may still have been applied.
                self.mark_config_dirty()

    async def _read_config(self, data: dict) -> None:
        """Read work mode + TOU. Failures are non-fatal — keep prior values."""
        gen = self._config_gen

        system = await self._read("System", self.client.read_config, SYSTEM)
        if system is not None:
            data.update(decode_config(SYSTEM, system))
        battery = await self._read("Battery", self.client.read_config, BATTERY)
        if battery is not None:
            data.update(decode_config(BATTERY, battery))
        tou = await self._read("TOU", self.client.read_tou)
        if tou is not None:
            data.update(tou)
        ok = system is not None and tou is not None

        alerts = await self._read("Alert", self.client.read_alerts)
        if alerts is not None:
            data.update(alerts)

        # Live register read: authoritative for grid charge, solar sell, TOU on/off and
        # the currents. Background only (the first one is started by setup).
        if self.data is not None:
            self.start_settings_read()
            # The cloud caches read above lag the inverter: keep the register values.
            # No await from here on, so a finished register read cannot be overwritten.
            for key in self._settings_keys:
                if key in self.data:
                    data[key] = self.data[key]

        if gen != self._config_gen and self.data:
            # A write landed while we were reading: what we read may predate it, so keep
            # the written (optimistic) values and stay dirty to re-read next poll.
            for key in CONFIG_KEYS:
                if key in self.data:
                    data[key] = self.data[key]
            return

        self._carry_forward_config(data)  # fill any keys a failed read left missing

        if ok:
            self._last_config_read = time.monotonic()
            self._config_dirty = False

    def _carry_forward_config(self, data: dict) -> None:
        if not self.data:
            return
        for key in CONFIG_KEYS:
            if key not in data and key in self.data:
                data[key] = self.data[key]
