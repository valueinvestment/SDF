import json
import pytest
from gateway.ws_gateway import WebSocketGateway
from simulator.detail_simulator import DetailSimulator
from telemetry.codec import FleetEntity


class FakeTransport:
    def __init__(self):
        self.published: list[list[FleetEntity]] = []

    async def publish_entities(self, entities):
        self.published.append(list(entities))


@pytest.mark.asyncio
async def test_sync_entities_reaches_transport_detail_sim_and_registry():
    transport, detail = FakeTransport(), DetailSimulator(seed=1)
    gw = WebSocketGateway(transport=transport, detail_sim=detail)
    payload = {"entities": [
        {"id": "M7", "category": "machine", "x": 1, "z": 2},
        {"id": "R7", "category": "robot", "x": 3, "z": 4},
        {"id": "bad/id", "category": "machine", "x": 0, "z": 0},
    ]}
    await gw.handle_client_message(None, json.dumps({"type": "sync_entities", "payload": payload}))
    assert [e.id for e in transport.published[-1]] == ["M7", "R7"]
    assert detail.has_machine("M7") and not detail.has_machine("M1")
    assert gw.get_entity_category("R7") == "robot"
    assert gw.get_entity_position("M7") == (1.0, 2.0)
    assert gw.get_entity_position("bad/id") is None


@pytest.mark.asyncio
async def test_duplicate_ids_keep_the_last_entry():
    transport = FakeTransport()
    gw = WebSocketGateway(transport=transport)
    await gw.apply_entities([FleetEntity(id="X", kind="robot", x=0, z=0),
                             FleetEntity(id="X", kind="machine", x=1, z=1)])
    assert [(e.id, e.kind) for e in transport.published[-1]] == [("X", "machine")]
    assert gw.get_entity_category("X") == "machine"


@pytest.mark.asyncio
async def test_apply_entities_directly():
    transport = FakeTransport()
    gw = WebSocketGateway(transport=transport)
    await gw.apply_entities([FleetEntity(id="M1", kind="machine", x=3, z=3)])
    assert gw.get_entity_category("M1") == "machine"
    assert transport.published[-1][0].id == "M1"


class FakeWs:
    def __init__(self):
        self.sent: list[str] = []

    async def send_text(self, data):
        self.sent.append(data)


def _sync(entities_payload) -> str:
    return json.dumps({"type": "sync_entities", "payload": entities_payload})


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [
    {"category": "machine", "x": 1, "z": 2},                 # missing id
    {"id": 7, "category": "machine", "x": 1, "z": 2},        # non-str id
    {"id": "M9", "category": "machine", "x": None, "z": 2},  # x null
    {"id": "M9", "category": "machine", "z": 2},             # x missing
    {"id": "M9", "category": "machine", "x": "nan", "z": 2}, # NaN string
    {"id": "M9", "category": "machine", "x": "inf", "z": 2}, # inf string
    {"id": "M9", "category": "machine", "x": "abc", "z": 2}, # non-numeric string
    {"id": "M9", "category": "machine", "x": True, "z": 2},  # bool
    {"id": "M9", "category": "machine", "x": [1], "z": 2},   # list
    {"id": "M9", "category": "conveyor", "x": 1, "z": 2},    # unknown category
    "M9",                                                    # non-dict entry
    None,                                                    # null entry
])
async def test_malformed_entity_is_skipped_and_rest_synced(bad):
    transport = FakeTransport()
    gw = WebSocketGateway(transport=transport)
    good = {"id": "M1", "category": "machine", "x": 1, "z": 2}
    await gw.handle_client_message(None, _sync({"entities": [bad, good]}))
    assert [e.id for e in transport.published[-1]] == ["M1"]


@pytest.mark.asyncio
async def test_numeric_string_coordinates_still_accepted():
    transport = FakeTransport()
    gw = WebSocketGateway(transport=transport)
    await gw.handle_client_message(None, _sync({"entities": [
        {"id": "M1", "category": "machine", "x": "1.5", "z": "-2"}]}))
    assert gw.get_entity_position("M1") == (1.5, -2.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [None, "x", [1], {"entities": None}, {"entities": "M1"}, {}])
async def test_unusable_payload_is_ignored_not_wiping_fleet(payload):
    transport = FakeTransport()
    gw = WebSocketGateway(transport=transport)
    await gw.apply_entities([FleetEntity(id="M1", kind="machine", x=0, z=0)])
    await gw.handle_client_message(None, _sync(payload))
    assert len(transport.published) == 1
    assert gw.get_entity_category("M1") == "machine" and gw.get_entity_position("M1") == (0, 0)


@pytest.mark.asyncio
async def test_non_object_message_is_ignored():
    gw = WebSocketGateway(transport=FakeTransport())
    await gw.handle_client_message(None, "[1, 2]")
    await gw.handle_client_message(None, "5")


@pytest.mark.asyncio
async def test_broadcast_refuses_nan():
    gw = WebSocketGateway()
    ws = FakeWs()
    gw._clients.add(ws)
    await gw.broadcast({"v": float("nan")})
    assert ws.sent == []
    await gw.broadcast({"v": 1.0})
    assert ws.sent == ['{"v": 1.0}']


@pytest.mark.asyncio
async def test_valid_subscribe_detail_is_recorded():
    gw = WebSocketGateway()
    ws = FakeWs()
    await gw.handle_client_message(ws, json.dumps({"type": "subscribe_detail", "payload": {"entityId": "M1"}}))
    assert gw._detail_subscriptions[ws] == "M1"


@pytest.mark.asyncio
@pytest.mark.parametrize("msg", [
    {"type": "subscribe_detail"},                               # missing payload
    {"type": "subscribe_detail", "payload": None},               # null payload
    {"type": "subscribe_detail", "payload": "M1"},               # non-dict payload
    {"type": "subscribe_detail", "payload": {}},                 # missing entityId
    {"type": "subscribe_detail", "payload": {"entityId": 7}},    # non-str entityId
    {"type": "subscribe_detail", "payload": {"entityId": None}}, # null entityId
])
async def test_malformed_subscribe_detail_is_ignored(msg):
    gw = WebSocketGateway()
    ws = FakeWs()
    gw._clients.add(ws)
    await gw.handle_client_message(ws, json.dumps(msg))
    assert ws not in gw._detail_subscriptions


@pytest.mark.asyncio
async def test_broadcast_detail_refuses_nan():
    gw = WebSocketGateway()
    ws = FakeWs()
    gw._clients.add(ws)
    gw._detail_subscriptions[ws] = "M1"
    await gw.broadcast_detail("M1", {"v": float("inf")})
    assert ws.sent == []
    await gw.broadcast_detail("M1", {"v": 2})
    assert ws.sent == ['{"v": 2}']
