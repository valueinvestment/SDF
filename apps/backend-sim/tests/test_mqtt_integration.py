"""Live-broker tests. Run inside compose:
docker compose run --rm -e SDF_MQTT_TEST_HOST=mosquitto api uv run --group dev pytest -m mqtt -v
"""
import asyncio
import os
import time
import pytest

aiomqtt = pytest.importorskip("aiomqtt")
HOST = os.environ.get("SDF_MQTT_TEST_HOST")
pytestmark = [pytest.mark.mqtt, pytest.mark.skipif(not HOST, reason="set SDF_MQTT_TEST_HOST to run against a live broker")]

from simulator.mqtt_runner import DeviceLink  # noqa: E402
from telemetry.codec import DispatchCmd, FleetEntity, MachineTelemetry, decode, decode_status, encode  # noqa: E402
from telemetry.mqtt_transport import MqttTransport  # noqa: E402
from telemetry.store import DeviceStateStore  # noqa: E402
from telemetry.topics import device_topic, entities_topic  # noqa: E402


def site():
    return f"it{time.time_ns() % 10_000_000}"   # isolate retained state per test


async def wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(0.05)
    return False


async def noop(link):
    return None


async def watch_statuses(client, out):
    async for m in client.messages:
        out.append((m.retain, decode_status(bytes(m.payload) if m.payload else b"")))


async def clear_retained(*topics):
    """Every test clears the retained topics it may have created, pass or fail, so the
    shared broker does not accumulate sdf/it*/... leftovers."""
    async with aiomqtt.Client(HOST, identifier=f"cleanup-{time.time_ns()}") as c:
        for topic in topics:
            await c.publish(topic, b"", qos=1, retain=True)


async def drop_bridge_session(s):
    # The bridge's persistent session (one id per test site) would otherwise linger until
    # mosquitto's persistent_client_expiration (1h); a clean-session connect drops it now.
    async with aiomqtt.Client(HOST, identifier=f"sdf-bridge-{s}", clean_session=True):
        pass


@pytest.mark.asyncio
async def test_crash_triggers_lwt_offline():
    s = site()
    status = device_topic(s, "robot", "R1", "status")
    seen = []
    link = DeviceLink(site=s, kind="robot", device_id="R1", on_connected=noop, host=HOST, keepalive=5)
    try:
        async with aiomqtt.Client(HOST, identifier=f"watch-{s}") as watcher:
            await watcher.subscribe(status, qos=1)
            task = asyncio.create_task(watch_statuses(watcher, seen))
            link.start()
            assert await wait_for(lambda: any(st and st.state == "online" for _, st in seen))
            await link.crash()
            assert await wait_for(lambda: any(st and st.reason == "lwt" for _, st in seen), timeout=15)
            task.cancel()
    finally:
        await link.stop()
        await clear_retained(status)   # the LWT is retained by design


@pytest.mark.asyncio
async def test_graceful_remove_publishes_shutdown_and_clears_retained():
    s = site()
    status = device_topic(s, "machine", "M1", "status")
    link = DeviceLink(site=s, kind="machine", device_id="M1", on_connected=noop, host=HOST)
    try:
        link.start()
        assert await wait_for(lambda: link.is_up)
        await link.stop(clear=True)
        seen = []
        async with aiomqtt.Client(HOST, identifier=f"late-{s}") as late:
            await late.subscribe(status, qos=1)
            task = asyncio.create_task(watch_statuses(late, seen))
            await asyncio.sleep(1.0)
            task.cancel()
        assert seen == []   # nothing retained any more
    finally:
        await link.stop()
        await clear_retained(status)   # no-op when the test passed


@pytest.mark.asyncio
async def test_bridge_receives_telemetry_and_retains_entities():
    s = site()
    store = DeviceStateStore()
    bridge = MqttTransport(store, site=s, host=HOST)
    try:
        await bridge.publish_entities([FleetEntity(id="M1", kind="machine", x=1, z=1)])
        await bridge.start()
        assert await wait_for(lambda: bridge.broker_state == "connected")
        async with aiomqtt.Client(HOST, identifier=f"pub-{s}") as pub:
            await pub.publish(device_topic(s, "machine", "M1", "telemetry"),
                              encode(MachineTelemetry(ts=1, seq=1, vibration=1, temperature=2, current=3, status="normal")))
            assert await wait_for(lambda: "M1" in store.machine_states())
            got = []
            await pub.subscribe(entities_topic(s), qos=1)
            async def first():
                async for m in pub.messages:
                    got.append(m)
                    return
            await asyncio.wait_for(first(), timeout=5)
            assert got[0].retain
    finally:
        await bridge.stop()
        await clear_retained(entities_topic(s))
        await drop_bridge_session(s)


@pytest.mark.asyncio
async def test_bridge_command_reaches_robot_link():
    s = site()
    received: list[bytes] = []

    async def on_command(link, payload):
        received.append(payload)

    # on_connected runs only after the cmd SUBACK (is_up flips before it).
    subscribed = asyncio.Event()

    async def on_connected(_link):
        subscribed.set()

    link = DeviceLink(site=s, kind="robot", device_id="R1", on_connected=on_connected,
                      on_command=on_command, host=HOST)
    bridge = MqttTransport(DeviceStateStore(), site=s, host=HOST)
    try:
        link.start()
        assert await wait_for(subscribed.is_set)
        await bridge.start()
        assert await wait_for(lambda: bridge.broker_state == "connected")
        cmd = DispatchCmd(missionId="m-it", targetMachineId="M1", path=[[1, 1]], issuedAt=1)
        assert await bridge.send_dispatch("R1", cmd) is True
        assert await wait_for(lambda: received)
        assert decode(DispatchCmd, received[0]) == cmd
    finally:
        await bridge.stop()
        await link.stop(clear=True)
        await clear_retained(device_topic(s, "robot", "R1", "status"))
        await drop_bridge_session(s)
