import asyncio
import pytest
import aiomqtt
from telemetry.codec import DeviceStatus, FleetEntity, MachineTelemetry, RouteChanged, encode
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

    async def publish(self, topic, payload, qos=0, retain=False):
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

    t = MqttTransport(store, site="local", host="x", client_factory=factory, sleep=fake_sleep, rand=lambda: 0.5)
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
