import asyncio
import pytest
import aiomqtt
from telemetry.codec import DeviceStatus, DispatchCmd, FleetEntity, MachineTelemetry, RouteChanged, decode, encode
from telemetry.factory import build_transport
from telemetry.mqtt_transport import MqttTransport
from telemetry.store import DeviceStateStore


class FakeMessage:
    def __init__(self, topic, payload, retain=False):
        self.topic = topic
        self.payload = payload
        self.retain = retain


class FakeClient:
    """Async-context-manager stand-in for aiomqtt.Client."""

    def __init__(self, inbox):
        self.subscribed: list[tuple[str, int]] = []
        self.published: list[tuple[str, bytes, int, bool]] = []
        self._inbox = inbox

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def subscribe(self, topic, qos=0):
        self.subscribed.append((topic, qos))

    async def publish(self, topic, payload, qos=0, retain=False, timeout=None):
        self.published.append((topic, payload, qos, retain))

    @property
    def messages(self):
        async def gen():
            while True:
                item = await self._inbox.get()
                if item is None:
                    raise aiomqtt.MqttError("connection lost")
                yield item
        return gen()


def machine_payload(status="normal"):
    return encode(MachineTelemetry(ts=1, seq=1, vibration=1, temperature=2, current=3, status=status))


@pytest.mark.asyncio
async def test_routes_channels_into_store_and_counts_garbage():
    store = DeviceStateStore()
    store.set_known_devices({"M1": "machine", "R1": "robot"})
    t = MqttTransport(store, site="local", host="x", client_factory=lambda: None)
    t.handle_message("sdf/local/machine/M1/telemetry", machine_payload("fault"))
    t.handle_message("sdf/local/robot/R1/event",
                     encode(RouteChanged(ts=1, pathType="idle_patrol", waypoints=[[0, 0]])))
    t.handle_message("sdf/local/robot/R1/status", encode(DeviceStatus(state="offline", ts=1, reason="lwt")))
    t.handle_message("sdf/local/machine/M1/telemetry", b"{broken")
    t.handle_message("not/a/device/topic", b"{}")
    t.handle_message("sdf/other/machine/M1/telemetry", machine_payload())   # foreign site ignored
    assert store.machine_states()["M1"].status == "fault"
    assert store._devices["R1"].route is not None
    assert t.invalid_msgs == 2


@pytest.mark.asyncio
async def test_session_subscribes_publishes_pending_entities_and_reconnects():
    store = DeviceStateStore()
    inbox: asyncio.Queue = asyncio.Queue()
    clients: list[FakeClient] = []
    attempts = {"n": 0}
    sleeps: list[float] = []

    def factory():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise aiomqtt.MqttError("broker down")
        c = FakeClient(inbox)
        clients.append(c)
        return c

    async def fake_sleep(d):
        sleeps.append(d)

    t = MqttTransport(store, site="local", host="x", client_factory=factory, sleep=fake_sleep, rand=lambda: 0.5,
                      min_stable=0.0)   # every connected session counts as stable -> backoff resets
    await t.publish_entities([FleetEntity(id="M1", kind="machine", x=1, z=1)])   # before connect -> pending
    await t.start()
    for _ in range(50):
        if clients and clients[0].published:
            break
        await asyncio.sleep(0.01)

    c = clients[0]
    assert [s for s, _ in c.subscribed] == [
        "sdf/local/+/+/telemetry", "sdf/local/+/+/status", "sdf/local/+/+/event"]
    topic, payload, qos, retain = c.published[0]
    assert (topic, qos, retain) == ("sdf/local/fleet/entities", 1, True)
    assert t.broker_state == "connected"
    assert sleeps == [1.0] and t.reconnects == 1

    await inbox.put(FakeMessage("sdf/local/machine/M1/telemetry", machine_payload()))
    for _ in range(50):
        if store.machine_states():
            break
        await asyncio.sleep(0.01)
    assert "M1" in store.machine_states()

    await inbox.put(None)   # connection drops -> reconnect with reset backoff
    for _ in range(50):
        if len(clients) == 2:
            break
        await asyncio.sleep(0.01)
    assert sleeps[-1] == 1.0 and t.reconnects == 2
    await t.stop()
    assert t._task is None


@pytest.mark.asyncio
async def test_publish_entities_while_connected_goes_out_immediately():
    store = DeviceStateStore()
    inbox: asyncio.Queue = asyncio.Queue()
    c = FakeClient(inbox)
    t = MqttTransport(store, site="local", host="x", client_factory=lambda: c)
    await t.start()
    for _ in range(50):
        if t.broker_state == "connected":
            break
        await asyncio.sleep(0.01)
    await t.publish_entities([FleetEntity(id="R1", kind="robot", x=1, z=1)])
    assert c.published[-1][0] == "sdf/local/fleet/entities"
    assert store.machine_ids == []
    h = t.health()
    assert h["transport"] == "mqtt" and h["broker"] == "connected"
    await t.stop()


def test_factory_builds_mqtt_transport():
    t = build_transport({"TELEMETRY_TRANSPORT": "mqtt", "MQTT_HOST": "broker", "SDF_SITE": "s1"}, DeviceStateStore())
    assert isinstance(t, MqttTransport)


class ExplodingStore(DeviceStateStore):
    def on_telemetry(self, kind, device_id, telemetry):
        raise RuntimeError("store bug")


@pytest.mark.asyncio
async def test_store_exception_is_counted_and_does_not_kill_the_bridge():
    store = ExplodingStore()
    store.set_known_devices({"M1": "machine", "R1": "robot"})
    inbox: asyncio.Queue = asyncio.Queue()
    c = FakeClient(inbox)
    t = MqttTransport(store, site="local", host="x", client_factory=lambda: c)
    await t.start()
    await inbox.put(FakeMessage("sdf/local/machine/M1/telemetry", machine_payload()))
    await inbox.put(FakeMessage("sdf/local/robot/R1/status", encode(DeviceStatus(state="offline", ts=1, reason="lwt"))))
    for _ in range(50):
        if store._devices["R1"].offline_reported:
            break
        await asyncio.sleep(0.01)
    assert store._devices["R1"].offline_reported    # later messages still processed
    assert not t._task.done()
    h = t.health()
    assert h["handler_errors"] == 1 and h["invalid_msgs"] == 0
    await t.stop()


class StopLoop(Exception):
    pass


@pytest.mark.asyncio
async def test_broker_state_stays_reconnecting_when_subscribe_fails():
    states_at_subscribe: list[str] = []
    t: MqttTransport

    class RejectingSubscribeClient(FakeClient):
        async def subscribe(self, topic, qos=0):
            states_at_subscribe.append(t.broker_state)
            raise aiomqtt.MqttError("not authorized")

    async def fake_sleep(d):
        await asyncio.Event().wait()   # park the reconnect loop after the first failed session

    t = MqttTransport(DeviceStateStore(), site="local", host="x",
                      client_factory=lambda: RejectingSubscribeClient(asyncio.Queue()), sleep=fake_sleep)
    await t.start()
    for _ in range(50):
        if states_at_subscribe:
            break
        await asyncio.sleep(0.01)
    assert states_at_subscribe == ["reconnecting"]   # not "connected" before SUBSCRIBE succeeded
    await t.stop()


def test_invalid_site_fails_fast_at_construction():
    with pytest.raises(ValueError, match="SDF_SITE"):
        MqttTransport(DeviceStateStore(), site="a/b", host="x", client_factory=lambda: None)
    with pytest.raises(ValueError, match="SDF_SITE"):
        build_transport({"TELEMETRY_TRANSPORT": "mqtt", "SDF_SITE": "+"}, DeviceStateStore())


@pytest.mark.asyncio
async def test_unexpected_error_marks_failed_and_restarts_the_bridge(capsys):
    """A non-MQTT exception escaping the session must not silently kill the only bridge
    task: it is logged, health shows broker=failed + crashes, and the loop restarts."""
    inbox: asyncio.Queue = asyncio.Queue()
    clients: list[FakeClient] = []
    attempts = {"n": 0}
    states_during_backoff: list[tuple[str, int]] = []

    def factory():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("unexpected library bug")
        c = FakeClient(inbox)
        clients.append(c)
        return c

    t: MqttTransport

    async def fake_sleep(d):
        h = t.health()
        states_during_backoff.append((h["broker"], h["crashes"]))

    t = MqttTransport(DeviceStateStore(), site="local", host="x", client_factory=factory,
                      sleep=fake_sleep, rand=lambda: 0.5)
    await t.start()
    for _ in range(50):
        if t.broker_state == "connected":
            break
        await asyncio.sleep(0.01)
    assert states_during_backoff == [("failed", 1)]
    assert t.broker_state == "connected" and len(clients) == 1
    assert not t._task.done()
    out = capsys.readouterr().out
    assert "[mqtt-bridge] task crashed" in out and "unexpected library bug" in out
    await t.stop()


def test_health_key_sets_match_between_transports():
    from telemetry.transport import LoopbackTransport
    mqtt_keys = set(MqttTransport(DeviceStateStore(), site="local", host="x", client_factory=lambda: None).health())
    loop_keys = set(LoopbackTransport(DeviceStateStore(), seed=1).health())
    assert mqtt_keys == loop_keys and "handler_errors" in mqtt_keys


@pytest.mark.asyncio
async def test_send_dispatch_publishes_qos1_not_retained():
    store = DeviceStateStore()
    c = FakeClient(asyncio.Queue())
    t = MqttTransport(store, site="local", host="x", client_factory=lambda: c)
    cmd = DispatchCmd(missionId="m-1", targetMachineId="M1", path=[[1, 1]], issuedAt=5)
    assert await t.send_dispatch("R1", cmd) is False          # not connected yet
    await t.start()
    for _ in range(50):
        if t.broker_state == "connected":
            break
        await asyncio.sleep(0.01)
    assert await t.send_dispatch("R1", cmd) is True
    topic, payload, qos, retain = c.published[-1]
    assert (topic, qos, retain) == ("sdf/local/robot/R1/cmd", 1, False)
    assert decode(DispatchCmd, payload) == cmd
    n = len(c.published)
    assert await t.send_dispatch("R/1", cmd) is False         # not a usable topic level
    assert len(c.published) == n
    await t.stop()
