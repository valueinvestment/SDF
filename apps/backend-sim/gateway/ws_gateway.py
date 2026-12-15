import json
import math
from fastapi import WebSocket
from telemetry.codec import FleetEntity
from telemetry.topics import TopicError, validate_id

def _coord(v) -> float | None:
    """A finite float from an int/float or a numeric string; None otherwise."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
    elif isinstance(v, str):
        try:
            f = float(v)
        except ValueError:
            return None
    else:
        return None
    return f if math.isfinite(f) else None


def _parse_entity(e) -> FleetEntity | None:
    if not isinstance(e, dict):
        return None
    eid, kind = e.get("id"), e.get("category")
    if not isinstance(eid, str) or kind not in ("machine", "robot"):
        return None
    x, z = _coord(e.get("x")), _coord(e.get("z"))
    if x is None or z is None:
        return None
    return FleetEntity(id=eid, kind=kind, x=x, z=z)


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
        if not isinstance(msg, dict):
            return
        t = msg.get("type")
        if t == "subscribe_detail":
            payload = msg.get("payload")
            entity_id = payload.get("entityId") if isinstance(payload, dict) else None
            if not isinstance(entity_id, str):
                print(f"[gateway] subscribe_detail ignored: bad payload {ascii(payload)[:200]}", flush=True)
                return
            self._detail_subscriptions[ws] = entity_id
        elif t == "unsubscribe_detail":
            self._detail_subscriptions.pop(ws, None)
        elif t == "sync_entities":
            await self._handle_sync_entities(msg.get("payload", {}))

    async def _handle_sync_entities(self, payload) -> None:
        raw = payload.get("entities") if isinstance(payload, dict) else None
        if not isinstance(raw, list):
            # No usable entity list: ignore rather than wipe the fleet.
            print(f"[gateway] sync_entities ignored: no entity list in {type(payload).__name__} payload", flush=True)
            return
        entities: list[FleetEntity] = []
        for e in raw:
            entity = _parse_entity(e)
            if entity is None:
                print(f"[gateway] skipped malformed entity {ascii(e)[:200]}", flush=True)
                continue
            entities.append(entity)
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
            data = json.dumps(message, allow_nan=False)
        except Exception as e:
            print(f"[broadcast] json.dumps failed: {ascii(str(e))}", flush=True)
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
        try:
            data = json.dumps(message, allow_nan=False)
        except Exception as e:
            print(f"[broadcast_detail] json.dumps failed for {ascii(entity_id)}: {ascii(str(e))}", flush=True)
            return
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
