import json
from fastapi import WebSocket
from telemetry.codec import FleetEntity
from telemetry.topics import TopicError, validate_id

class WebSocketGateway:
    def __init__(self, transport=None, detail_sim=None):
        self._clients: set[WebSocket] = set()
        self._detail_subscriptions: dict[WebSocket, str] = {}
        self._transport = transport
        self._detail_sim = detail_sim
        # entity_id -> "machine" | "robot"
        self._entity_registry: dict[str, str] = {}
        self._entity_positions: dict[str, tuple[float, float]] = {}

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)
        print(f"[gateway] connect id={id(self)} clients={len(self._clients)}", flush=True)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)
        self._detail_subscriptions.pop(ws, None)

    async def handle_client_message(self, ws: WebSocket, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except Exception:
            return
        t = msg.get("type")
        if t == "subscribe_detail":
            self._detail_subscriptions[ws] = msg["payload"]["entityId"]
        elif t == "unsubscribe_detail":
            self._detail_subscriptions.pop(ws, None)
        elif t == "sync_entities":
            await self._handle_sync_entities(msg.get("payload", {}))

    async def _handle_sync_entities(self, payload: dict) -> None:
        entities = [
            FleetEntity(id=e["id"], kind=e["category"], x=float(e["x"]), z=float(e["z"]))
            for e in payload.get("entities", [])
            if e.get("category") in ("machine", "robot")
        ]
        await self.apply_entities(entities)

    async def apply_entities(self, entities: list[FleetEntity]) -> None:
        """Single path for the desired device set: frontend sync and startup defaults."""
        # Dedupe once at the boundary (last entry wins) so store, fleet, detail_sim and the
        # retained MQTT payload all agree on one kind/position per id.
        entities = list({e.id: e for e in entities}.values())
        valid: list[FleetEntity] = []
        for e in entities:
            try:
                validate_id(e.id)
            except TopicError:
                print(f"[gateway] rejected entity id {ascii(e.id)}", flush=True)
                continue
            valid.append(e)
        if self._transport is not None:
            await self._transport.publish_entities(valid)
        if self._detail_sim is not None:
            self._detail_sim.sync_machines([e.id for e in valid if e.kind == "machine"])
        self._entity_registry = {e.id: e.kind for e in valid}
        self._entity_positions = {e.id: (e.x, e.z) for e in valid}
        print(f"[gateway] entities synced: {ascii([e.id for e in valid])}", flush=True)

    def get_entity_position(self, entity_id: str) -> tuple[float, float] | None:
        return self._entity_positions.get(entity_id)

    def get_entity_category(self, entity_id: str) -> str | None:
        """Return 'machine' or 'robot', or None if unknown."""
        cat = self._entity_registry.get(entity_id)
        if cat:
            return cat
        # Fallback for IDs not yet synced (legacy M/R prefix)
        if entity_id.startswith("M"):
            return "machine"
        if entity_id.startswith("R"):
            return "robot"
        return None

    async def broadcast(self, message: dict) -> None:
        try:
            data = json.dumps(message)
        except Exception as e:
            print(f"[broadcast] json.dumps failed: {e}", flush=True)
            return
        dead: set[WebSocket] = set()
        for client in list(self._clients):
            try:
                await client.send_text(data)
            except Exception:
                dead.add(client)
        self._clients -= dead

    async def broadcast_detail(self, entity_id: str, message: dict) -> None:
        """Send only to clients subscribed to entity_id"""
        data = json.dumps(message)
        dead: set[WebSocket] = set()
        for ws, eid in list(self._detail_subscriptions.items()):
            if eid == entity_id:
                try:
                    await ws.send_text(data)
                except Exception:
                    dead.add(ws)
        for ws in dead:
            self._clients.discard(ws)
            self._detail_subscriptions.pop(ws, None)

    @property
    def client_count(self) -> int:
        return len(self._clients)
