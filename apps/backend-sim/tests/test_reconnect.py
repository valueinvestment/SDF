import asyncio
import pytest
from telemetry.reconnect import reconnect_forever


class Boom(Exception):
    pass


@pytest.mark.asyncio
async def test_retries_with_growing_delay_and_resets_after_connect():
    delays: list[float] = []
    calls = {"n": 0}
    stop = {"flag": False}

    async def session(connected):
        calls["n"] += 1
        if calls["n"] == 3:
            connected()          # third attempt connects, then drops
        raise Boom("down")

    async def fake_sleep(d):
        delays.append(d)
        if len(delays) == 4:
            stop["flag"] = True

    retries = []
    await reconnect_forever(
        session, label="t", errors=(Boom,), sleep=fake_sleep, rand=lambda: 0.5,
        on_retry=lambda: retries.append(1), should_stop=lambda: stop["flag"],
    )
    # attempts: fail(1s) fail(2s) connect+drop -> reset (1s) fail(2s) -> stop
    assert delays == [1.0, 2.0, 1.0, 2.0]
    assert len(retries) == 4


@pytest.mark.asyncio
async def test_session_returning_normally_also_reconnects():
    stop = {"flag": False}
    seen = []

    async def session(connected):
        seen.append(1)

    async def fake_sleep(d):
        stop["flag"] = True

    await reconnect_forever(session, label="t", errors=(Boom,), sleep=fake_sleep,
                            rand=lambda: 0.5, should_stop=lambda: stop["flag"])
    assert seen == [1]


@pytest.mark.asyncio
async def test_unlisted_errors_propagate():
    async def session(connected):
        raise KeyError("bug")

    with pytest.raises(KeyError):
        await reconnect_forever(session, label="t", errors=(Boom,), sleep=asyncio.sleep)


@pytest.mark.asyncio
async def test_should_stop_during_sleep_exits_without_extra_on_retry():
    stop = {"flag": False}
    retries = []

    async def session(connected):
        raise Boom("down")

    async def fake_sleep(d):
        stop["flag"] = True  # should_stop flips while "inside" the sleep

    await reconnect_forever(
        session, label="t", errors=(Boom,), sleep=fake_sleep, rand=lambda: 0.5,
        on_retry=lambda: retries.append(1), should_stop=lambda: stop["flag"],
    )
    assert len(retries) == 1  # the retry before the sleep that flips the flag; no further retry


@pytest.mark.asyncio
async def test_cancellation_stops_the_loop():
    async def session(connected):
        await asyncio.sleep(10)

    task = asyncio.create_task(reconnect_forever(session, label="t", errors=(Boom,)))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
