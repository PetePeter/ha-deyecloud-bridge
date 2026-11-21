"""The async command loop: confirmation, busy retries and the overall deadline."""
import asyncio
import importlib

import pytest

api = importlib.import_module("deyecloud.api")
_real_sleep = asyncio.sleep


class _Clock:
    """Fake monotonic time, advanced by the patched asyncio.sleep."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds
        await _real_sleep(0)  # still yield, so concurrent commands interleave


class _FakeCloud(api.DeyeCloudClient):
    """Real client with scripted HTTP answers instead of the network."""

    def __init__(self, posts, orders=()):
        async def run(func, *args):  # stands in for hass.async_add_executor_job
            return func(*args)
        super().__init__("id", "secret", "e", "p", device_sn="SN1", executor=run)
        self._posts, self._orders = list(posts), list(orders)
        self.gets = 0

    def _post(self, path, payload, auth=True):
        return self._posts.pop(0)

    def _get(self, path):
        self.gets += 1
        answer = self._orders.pop(0) if self._orders else {"status": 100}
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(api.asyncio, "sleep", c.sleep)
    monkeypatch.setattr(api.time, "monotonic", lambda: c.now)
    return c


def _run(client):
    return asyncio.run(client.set_work_mode("SELLING_FIRST"))


def test_confirmed_order(clock):
    cloud = _FakeCloud([{"success": True, "orderId": 7}],
                       [{"status": 100}, api.DeyeApiError("blip"), {"status": 666}])
    _run(cloud)
    assert cloud.gets == 3  # a failed poll is retried, not fatal


def test_synchronous_answer_without_order_id(clock):
    _run(_FakeCloud([{"success": True}]))
    assert clock.sleeps == []


def test_busy_cloud_is_retried(clock):
    busy = {"success": False, "msg": "concurrent command running"}
    cloud = _FakeCloud([busy, busy, {"success": True, "orderId": 1}], [{"status": 666}])
    _run(cloud)
    assert clock.sleeps[:2] == [api.BUSY_WAIT, api.BUSY_WAIT]


def test_busy_gives_up_after_the_retries(clock):
    busy = {"success": False, "msg": "concurrent command running"}
    with pytest.raises(api.DeyeApiError, match="rejected"):
        _run(_FakeCloud([busy] * (api.BUSY_RETRIES + 1)))
    assert clock.sleeps == [api.BUSY_WAIT] * api.BUSY_RETRIES


def test_inverter_failure_status(clock):
    with pytest.raises(api.DeyeApiError, match="status 500"):
        _run(_FakeCloud([{"success": True, "orderId": 1}], [{"status": 500, "error": 540}]))


def test_unconfirmed_order_stops_at_the_overall_deadline(clock):
    busy = {"success": False, "msg": "concurrent command running"}
    start = clock.now
    with pytest.raises(api.DeyeApiError, match="not confirmed"):
        _run(_FakeCloud([busy, busy, {"success": True, "orderId": 1}]))  # pending forever
    assert clock.now - start <= api.ORDER_DEADLINE + api.ORDER_POLL


def test_orders_are_serialised_per_client(clock):
    log = []

    class _Tracking(_FakeCloud):
        def _post(self, path, payload, auth=True):
            log.append("send")
            return {"success": True, "orderId": 1}

        def _get(self, path):
            log.append("poll")
            return {"status": 666}

    cloud = _Tracking([])

    async def both():
        await asyncio.gather(cloud.set_work_mode("A"), cloud.set_work_mode("B"))

    asyncio.run(both())
    assert log == ["send", "poll", "send", "poll"]
