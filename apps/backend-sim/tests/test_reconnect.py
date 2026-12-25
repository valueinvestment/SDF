import asyncio
import pytest
from telemetry.reconnect import reconnect_forever, supervise_forever


class Boom(Exception):
    pass


@pytest.mark.asyncio
async def test_retries_with_growing_delay_and_resets_after_connect():
    delays: list[float] = []
    calls = {"n": 0}
    stop = {"flag": False}

    now = {"t": 0.0}

    async def session(connected):
        calls["n"] += 1
        if calls["n"] == 3:
            connected()          # third attempt connects, stays up 10s, then drops
            now["t"] += 10.0
        raise Boom("down")

    async def fake_sleep(d):
        delays.append(d)
        if len(delays) == 4:
            stop["flag"] = True

    retries = []
    await reconnect_forever(
        session, label="t", errors=(Boom,), sleep=fake_sleep, rand=lambda: 0.5,
        on_retry=lambda: retries.append(1), should_stop=lambda: stop["flag"],
        clock=lambda: now["t"], min_stable=5.0,
    )
    # attempts: fail(1s) fail(2s) stable connect+drop -> reset (1s) fail(2s) -> stop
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


async def _run_short_sessions(n, *, durations, client_id="sdf-x"):
    """n sessions that each connect, last durations[i] seconds, then drop."""
    now = {"t": 0.0}
    delays: list[float] = []
    stop = {"flag": False}
    calls = {"n": 0}

    async def session(connected):
        connected()
        now["t"] += durations[calls["n"]]
        calls["n"] += 1
        raise Boom("kicked")

    async def fake_sleep(d):
        delays.append(d)
        now["t"] += d
        if len(delays) == n:
            stop["flag"] = True

    await reconnect_forever(
        session, label="t", errors=(Boom,), sleep=fake_sleep, rand=lambda: 0.5,
        should_stop=lambda: stop["flag"], clock=lambda: now["t"], min_stable=5.0,
        client_id=client_id,
    )
    return delays


@pytest.mark.asyncio
async def test_short_sessions_do_not_reset_backoff_and_warn_once(capsys):
    # Takeover loop: another process with the same client id kicks us right after connect.
    delays = await _run_short_sessions(5, durations=[0.1] * 5)
    assert delays == [1.0, 2.0, 4.0, 8.0, 16.0]       # backs off instead of ~1s forever
    out = capsys.readouterr().out
    assert out.count("possible duplicate client id 'sdf-x'") == 1


@pytest.mark.asyncio
async def test_stable_session_resets_backoff_and_ends_flap_episode(capsys):
    # 3 short (warn), 1 stable (reset + episode over), 3 short again (warn again).
    delays = await _run_short_sessions(7, durations=[0.1, 0.1, 0.1, 60.0, 0.1, 0.1, 0.1])
    assert delays == [1.0, 2.0, 4.0, 1.0, 2.0, 4.0, 8.0]
    assert capsys.readouterr().out.count("possible duplicate client id") == 2


@pytest.mark.asyncio
async def test_two_short_sessions_are_not_a_flap(capsys):
    await _run_short_sessions(2, durations=[0.1, 0.1])
    assert "possible duplicate" not in capsys.readouterr().out


@pytest.mark.asyncio
async def test_supervise_restarts_after_unexpected_error_with_backoff(capsys):
    runs = {"n": 0}
    delays: list[float] = []
    crashes: list[BaseException] = []

    async def run():
        runs["n"] += 1
        if runs["n"] < 3:
            raise KeyError("bug")

    async def fake_sleep(d):
        delays.append(d)

    await supervise_forever(run, label="t", sleep=fake_sleep, rand=lambda: 0.5, on_crash=crashes.append)
    assert runs["n"] == 3 and delays == [1.0, 2.0]   # third run returned normally -> done
    assert [type(e) for e in crashes] == [KeyError, KeyError]
    out = capsys.readouterr().out
    assert "task crashed" in out and "KeyError" in out and "restart #2" in out


@pytest.mark.asyncio
async def test_supervise_does_not_restart_once_stopping(capsys):
    runs = {"n": 0}

    async def run():
        runs["n"] += 1
        raise KeyError("bug during stop")

    await supervise_forever(run, label="t", sleep=asyncio.sleep, should_stop=lambda: True)
    assert runs["n"] == 1
    assert "KeyError" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_supervise_lets_cancellation_through():
    async def run():
        await asyncio.sleep(10)

    task = asyncio.create_task(supervise_forever(run, label="t"))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
