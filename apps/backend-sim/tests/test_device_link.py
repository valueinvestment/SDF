"""DeviceLink unit tests against a fake aiomqtt client (no broker)."""
import asyncio
import socket
import time

import aiomqtt
import pytest

from simulator.fleet import Fleet
from simulator import mqtt_runner
from simulator.mqtt_runner import DeviceLink, SimulatorRunner
from telemetry.codec import FleetEntities, FleetEntity, MachineTelemetry, RouteChanged, decode_status, encode

STATUS = "sdf/local/machine/M1/status"
TELEMETRY = "sdf/local/machine/M1/telemetry"
EVENT = "sdf/local/machine/M1/event"


class FakeSock:
    def __init__(self, client):
        self.client = client
        self.calls: list = []

    def shutdown(self, how):
        self.calls.append(("shutdown", how))
        if self.client.eof_on_shutdown:
            self.client.drop()

    def close(self):
        self.calls.append("close")


class FakePaho:
    def __init__(self, sock):
        self._sock = sock

    def socket(self):
        return self._sock


class FakeMessage:
    def __init__(self, topic, payload):
        self.topic, self.payload = topic, payload


class FakeClient:
    """Stand-in for aiomqtt.Client as DeviceLink uses it."""

    def __init__(self, identifier, will, *, hang=lambda topic: False, connect_gate=None,
                 connect_error=None, eof_on_shutdown=True):
        self.identifier, self.will = identifier, will
        self.published: list[tuple[str, bytes, int, bool, float | None]] = []
        self.hang = hang
        self.connect_gate = connect_gate
        self.connect_error = connect_error
        self.eof_on_shutdown = eof_on_shutdown
        self.graceful_disconnect = False
        self.subscriptions: list[tuple[str, int]] = []
        self._inbox: asyncio.Queue = asyncio.Queue()
        self.entered = False
        self.closed = False
        self._dropped = asyncio.Event()
        self.sock = FakeSock(self)
        self._client = FakePaho(self.sock)

    async def __aenter__(self):
        if self.connect_error is not None:
            raise self.connect_error
        if self.connect_gate is not None:
            await self.connect_gate.wait()
        self.entered = True
        return self

    async def __aexit__(self, *exc):
        if not self._dropped.is_set():
            self.graceful_disconnect = True   # aiomqtt sends DISCONNECT here
        self.closed = True
        return False

    async def publish(self, topic, payload=None, qos=0, retain=False, timeout=None):
        if self.closed:
            raise aiomqtt.MqttError("Could not publish message")
        if qos > 0:
            await asyncio.sleep(0.005)   # PUBACK round trip
            if self.closed:
                raise aiomqtt.MqttError("Operation timed out")   # disconnected before PUBACK
        if self.hang(topic):
            await asyncio.Event().wait()   # half-open socket: never completes
        self.published.append((topic, payload, qos, retain, timeout))

    async def subscribe(self, topic, qos=0, timeout=None):
        assert timeout is not None and timeout <= 3   # never aiomqtt's 10s default
        self.subscriptions.append((topic, qos))

    def deliver(self, topic, payload: bytes):
        self._inbox.put_nowait(FakeMessage(topic, payload))

    def drop(self):
        self._dropped.set()
        self._inbox.put_nowait(None)

    @property
    def messages(self):
        async def gen():
            while True:
                msg = await self._inbox.get()
                if msg is None or self._dropped.is_set():
                    raise aiomqtt.MqttError("connection lost")
                yield msg
        return gen()

    def statuses(self):
        return [(decode_status(p) if p else None, retain) for t, p, _, retain, _ in self.published if t.endswith("/status")]


async def noop(link):
    return None


def make_link(clients: list, device_id="M1", kind="machine", grace=0.2, on_command=None, **client_kw):
    def factory(identifier, will):
        c = FakeClient(identifier, will, **client_kw)
        clients.append(c)
        return c
    return DeviceLink(site="local", kind=kind, device_id=device_id, on_connected=noop,
                      on_command=on_command, client_factory=factory, grace=grace, clock=lambda: 1.0)


async def wait_for(pred, timeout=1.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(0.005)
    return False


def telemetry(seq=1):
    return MachineTelemetry(ts=1, seq=seq, vibration=1, temperature=2, current=3, status="normal")


@pytest.mark.asyncio
async def test_connect_announces_online_with_short_timeout():
    clients = []
    link = make_link(clients)
    link.start()
    assert await wait_for(lambda: link.is_up)
    assert await wait_for(lambda: clients[0].published)
    topic, payload, qos, retain, timeout = clients[0].published[0]
    assert (topic, qos, retain) == (STATUS, 1, True) and decode_status(payload).state == "online"
    assert timeout is not None and timeout <= 3
    assert clients[0].will.topic == STATUS
    await link.stop()


@pytest.mark.asyncio
async def test_publish_is_non_blocking_and_uses_short_timeouts():
    clients = []
    link = make_link(clients)
    link.start()
    assert await wait_for(lambda: link.is_up)
    assert link.publish("telemetry", telemetry(), qos=0) is True
    assert link.publish("event", RouteChanged(ts=1, pathType="idle_patrol", waypoints=[[0, 0]]), qos=1) is True
    assert await wait_for(lambda: len(clients[0].published) == 3)
    sent = {t: (q, to) for t, _, q, _, to in clients[0].published[1:]}
    assert sent[TELEMETRY][0] == 0 and sent[TELEMETRY][1] <= 1
    assert sent[EVENT][0] == 1 and sent[EVENT][1] <= 3
    await link.stop()


@pytest.mark.asyncio
async def test_publish_returns_false_when_down():
    link = make_link([])
    assert link.publish("telemetry", telemetry(), qos=0) is False


@pytest.mark.asyncio
async def test_telemetry_keeps_only_latest_while_a_publish_is_stuck():
    clients = []
    first = {"hang": True}

    def hang(topic):
        return topic == TELEMETRY and first.pop("hang", False)

    link = make_link(clients, hang=hang)
    link.start()
    assert await wait_for(lambda: link.is_up)
    link.publish("telemetry", telemetry(1), qos=0)    # in flight, stuck
    await asyncio.sleep(0.02)
    for seq in (2, 3, 4):
        link.publish("telemetry", telemetry(seq), qos=0)
    assert link.queued_telemetry == 1
    await link.stop()


@pytest.mark.asyncio
async def test_full_event_queue_drops_oldest_and_logs(capsys):
    clients = []
    link = make_link(clients, hang=lambda topic: topic == EVENT)
    link._event_queue_max = 2
    link.start()
    assert await wait_for(lambda: link.is_up)
    for i in range(4):
        link.publish("event", RouteChanged(ts=i, pathType="idle_patrol", waypoints=[[0, 0]]), qos=1)
        await asyncio.sleep(0)
    assert link.dropped_events >= 1
    assert "dropped" in capsys.readouterr().out
    await link.stop()


@pytest.mark.asyncio
async def test_hung_link_does_not_delay_other_links():
    clients: dict[str, list] = {}

    def link_factory(kind, device_id, on_connected, on_command):
        lst = clients.setdefault(device_id, [])
        hang = (lambda topic: "/telemetry" in topic) if device_id == "M1" else (lambda topic: False)
        def factory(identifier, will):
            c = FakeClient(identifier, will, hang=hang)
            lst.append(c)
            return c
        return DeviceLink(site="local", kind=kind, device_id=device_id, on_connected=on_connected,
                          on_command=on_command, client_factory=factory, grace=0.2)

    runner = SimulatorRunner(site="local", fleet=Fleet(seed=1, now=0.0), link_factory=link_factory, clock=lambda: 0.0)
    await runner.on_entities(encode(FleetEntities(ts=1, entities=[
        FleetEntity(id="M1", kind="machine", x=0, z=0), FleetEntity(id="M2", kind="machine", x=5, z=0)])))
    assert await wait_for(lambda: all(l.is_up for l in runner._links.values()))
    for i in range(3):   # M1's first telemetry publish hangs forever
        await asyncio.wait_for(runner.tick_once(now=0.1 * (i + 1), dt=0.1), timeout=0.05)
        await asyncio.sleep(0.01)
    m2 = [t for t, *_ in clients["M2"][0].published if t.endswith("/telemetry")]
    assert len(m2) >= 2
    await asyncio.wait_for(runner.shutdown(), timeout=2)


@pytest.mark.asyncio
async def test_stop_announces_shutdown_and_clears_then_disconnects():
    clients = []
    link = make_link(clients)
    link.start()
    assert await wait_for(lambda: link.is_up)
    await link.stop(clear=True)
    c = clients[0]
    assert [(s.state if s else None, s.reason if s else None, r) for s, r in c.statuses()] == [
        ("online", "connect", True), ("offline", "shutdown", True), (None, None, True)]
    assert c.graceful_disconnect and not link.is_up


@pytest.mark.asyncio
async def test_stop_while_connecting_publishes_offline_and_clear_once_connected():
    gate = asyncio.Event()
    clients = []
    link = make_link(clients, connect_gate=gate, grace=1.0)
    link.start()
    await asyncio.sleep(0.01)
    assert not link.is_up
    stopping = asyncio.create_task(link.stop(clear=True))
    await asyncio.sleep(0.01)
    gate.set()   # the session connects after stop() was requested
    await asyncio.wait_for(stopping, timeout=2)
    c = clients[0]
    states = [(s.state if s else None, r) for s, r in c.statuses()]
    assert ("online", True) not in states
    assert states == [("offline", True), (None, True)]
    assert c.graceful_disconnect
    assert len(clients) == 1   # no one-shot needed


@pytest.mark.asyncio
async def test_stop_without_any_session_does_one_shot_clear():
    clients = []
    calls = {"n": 0}

    def factory(identifier, will):
        calls["n"] += 1
        gate = asyncio.Event() if calls["n"] == 1 else None   # first connect never completes
        c = FakeClient(identifier, will, connect_gate=gate)
        clients.append(c)
        return c

    link = DeviceLink(site="local", kind="machine", device_id="M1", on_connected=noop,
                      client_factory=factory, grace=0.1, clock=lambda: 1.0)
    link.start()
    await asyncio.sleep(0.01)
    await asyncio.wait_for(link.stop(clear=True), timeout=2)
    one_shot = clients[-1]
    assert len(clients) == 2 and one_shot.will is None
    assert one_shot.identifier == clients[0].identifier
    assert [(s.state if s else None, s.reason if s else None) for s, _ in one_shot.statuses()] == [
        ("offline", "shutdown"), (None, None)]


@pytest.mark.asyncio
async def test_crash_shuts_socket_down_without_disconnect():
    clients = []
    link = make_link(clients)
    link.start()
    assert await wait_for(lambda: link.is_up)
    t0 = time.monotonic()
    await link.crash()
    assert time.monotonic() - t0 < 0.15
    c = clients[0]
    assert c.sock.calls == [("shutdown", socket.SHUT_RDWR)]   # never close() behind paho's back
    assert not c.graceful_disconnect   # no DISCONNECT -> broker fires the LWT
    assert not link.is_up and len(clients) == 1


@pytest.mark.asyncio
async def test_crash_is_bounded_even_if_the_session_never_notices():
    clients = []
    link = make_link(clients, eof_on_shutdown=False, grace=0.1)
    link.start()
    assert await wait_for(lambda: link.is_up)
    await asyncio.wait_for(link.crash(), timeout=1)
    assert not link.is_up


@pytest.mark.asyncio
async def test_revive_after_crash_reconnects():
    clients = []
    link = make_link(clients)
    link.start()
    assert await wait_for(lambda: link.is_up)
    await link.crash()
    link.start()
    assert await wait_for(lambda: len(clients) == 2 and link.is_up)
    await link.stop()


@pytest.mark.asyncio
async def test_on_connected_route_event_goes_out_after_online():
    clients = []

    async def on_connected(link):
        link.publish("event", RouteChanged(ts=1, pathType="idle_patrol", waypoints=[[0, 0]]), qos=1)

    link = DeviceLink(site="local", kind="robot", device_id="R1", on_connected=on_connected,
                      client_factory=lambda i, w: clients.append(FakeClient(i, w)) or clients[-1], grace=0.2)
    link.start()
    assert await wait_for(lambda: len(clients) == 1 and len(clients[0].published) == 2)
    assert [t.rsplit("/", 1)[1] for t, *_ in clients[0].published] == ["status", "event"]
    await link.stop()


def test_worst_case_shutdown_fits_docker_grace():
    # supervise() waits STOP_GRACE for control, then links stop concurrently: each does up to
    # two status publishes (clear) plus a two-phase bounded cancel. Docker kills after 10s.
    link = DeviceLink(site="s", kind="machine", device_id="M1", on_connected=noop)
    worst = mqtt_runner.STOP_GRACE + 2 * mqtt_runner.STATUS_TIMEOUT + 2 * link._grace
    assert worst < 8


CMD = "sdf/local/robot/R1/cmd"


@pytest.mark.asyncio
async def test_machine_link_subscribes_to_nothing():
    clients = []
    link = make_link(clients)
    link.start()
    assert await wait_for(lambda: link.is_up and clients[0].published)
    await asyncio.sleep(0.02)
    assert clients[0].subscriptions == []
    await link.stop()


@pytest.mark.asyncio
async def test_robot_link_subscribes_to_cmd_and_delivers_payloads():
    clients = []
    received: list[tuple[str, bytes]] = []

    async def on_command(link, payload):
        received.append((link.device_id, payload))

    link = make_link(clients, device_id="R1", kind="robot", on_command=on_command)
    link.start()
    assert await wait_for(lambda: clients and clients[0].subscriptions)
    assert clients[0].subscriptions == [(CMD, 1)]
    # online is announced before subscribing
    assert [t.rsplit("/", 1)[1] for t, *_ in clients[0].published][:1] == ["status"]
    clients[0].deliver(CMD, b'{"x":1}')
    assert await wait_for(lambda: received == [("R1", b'{"x":1}')])
    await link.stop()


@pytest.mark.asyncio
async def test_command_handler_exception_is_logged_and_link_stays_up(capsys):
    clients = []
    received: list[bytes] = []

    async def on_command(link, payload):
        if payload == b"boom":
            raise RuntimeError("dispatch bug")
        received.append(payload)

    link = make_link(clients, device_id="R1", kind="robot", on_command=on_command)
    link.start()
    assert await wait_for(lambda: clients and clients[0].subscriptions)
    clients[0].deliver(CMD, b"boom")
    clients[0].deliver(CMD, b"ok")
    assert await wait_for(lambda: received == [b"ok"])
    assert link.is_up and len(clients) == 1   # same session, no reconnect
    assert "dispatch bug" in capsys.readouterr().out
    await link.stop()


@pytest.mark.asyncio
async def test_unexpected_error_in_session_is_logged_and_link_restarts(capsys):
    """A non-MQTT exception must not silently end one device's link task (the device would
    stay offline while the rest of the process looks healthy): log it and restart the link."""
    clients = []
    sleeps: list[float] = []

    def factory(identifier, will):
        err = RuntimeError("unexpected library bug") if not clients else None
        c = FakeClient(identifier, will, connect_error=err)
        clients.append(c)
        return c

    async def fast_sleep(d):
        sleeps.append(d)
        await asyncio.sleep(0)

    link = DeviceLink(site="local", kind="machine", device_id="M1", on_connected=noop,
                      client_factory=factory, grace=0.2, clock=lambda: 1.0, sleep=fast_sleep,
                      rand=lambda: 0.5)
    link.start()
    assert await wait_for(lambda: len(clients) == 2 and link.is_up)
    assert sleeps == [1.0]
    out = capsys.readouterr().out
    assert "[device M1] task crashed" in out and "unexpected library bug" in out
    await link.stop()


@pytest.mark.asyncio
async def test_simulator_main_rejects_invalid_site(monkeypatch):
    monkeypatch.setenv("SDF_SITE", "a/b")
    with pytest.raises(ValueError, match="SDF_SITE"):
        await mqtt_runner.main()
