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
