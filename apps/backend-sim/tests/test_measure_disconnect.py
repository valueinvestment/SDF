import asyncio
import time

import pytest

from scripts.measure import disconnect_latency


@pytest.mark.asyncio
async def test_docker_cli_does_not_block_the_event_loop(monkeypatch):
    """While the docker CLI runs, the WS/MQTT readers must keep running (and timestamping)."""
    monkeypatch.setattr(disconnect_latency, "_docker_blocking", lambda *args: time.sleep(0.3))
    ticks: list[float] = []

    async def reader():
        while True:
            ticks.append(time.time())
            await asyncio.sleep(0.01)

    r = asyncio.create_task(reader())
    t0 = time.time()
    finished = await disconnect_latency.docker("kill", "x")
    r.cancel()
    assert finished - t0 >= 0.3
    assert len([t for t in ticks if t0 < t < finished]) >= 10   # loop kept running during the CLI call
