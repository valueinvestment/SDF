"""Wire payloads for the device topics (spec section 5). LoopbackTransport passes these same
models in-process, so both transports feed DeviceStateStore identical types."""
from typing import Annotated, Literal, Union
from pydantic import BaseModel, Field, FiniteFloat, TypeAdapter

DeviceKind = Literal["machine", "robot"]


class MachineTelemetry(BaseModel):
    ts: int  # device publish time, unix ms
    seq: int
    vibration: float
    temperature: float
    current: float
    status: Literal["normal", "degraded", "fault"]  # "offline" is decided by the api, never reported


class RobotTelemetry(BaseModel):
    ts: int
    seq: int
    x: float
    y: float
    heading: float
    status: Literal["idle", "moving", "dispatched", "arrived"]


class DeviceStatus(BaseModel):
    state: Literal["online", "offline"]
    ts: int
    reason: Literal["connect", "lwt", "shutdown"]


class RouteChanged(BaseModel):
    type: Literal["route_changed"] = "route_changed"
    ts: int
    pathType: Literal["idle_patrol", "dispatch"]
    waypoints: list[list[float]]
    targetEntityId: str | None = None
    eta: float = 0.0


class MissionAccepted(BaseModel):
    type: Literal["mission_accepted"] = "mission_accepted"
    ts: int
    missionId: str


class Arrived(BaseModel):
    type: Literal["arrived"] = "arrived"
    ts: int
    missionId: str


DeviceEvent = Annotated[Union[RouteChanged, MissionAccepted, Arrived], Field(discriminator="type")]
_EVENT_ADAPTER: TypeAdapter = TypeAdapter(DeviceEvent)


Point2D = Annotated[list[FiniteFloat], Field(min_length=2, max_length=2)]


class DispatchCmd(BaseModel):
    type: Literal["dispatch"] = "dispatch"
    missionId: str
    targetMachineId: str
    path: list[Point2D]  # exactly [x, y] per point: devices reject anything else at decode
    issuedAt: int


class FleetEntity(BaseModel):
    id: str
    kind: DeviceKind
    x: float
    z: float


class FleetEntities(BaseModel):
    ts: int
    entities: list[FleetEntity]


class ChaosCommand(BaseModel):
    deviceId: str
    action: Literal["crash", "revive"]


def encode(model: BaseModel) -> bytes:
    return model.model_dump_json().encode("utf-8")


def decode(model_cls, raw: bytes):
    """Raises ValueError (pydantic ValidationError) on malformed payloads."""
    return model_cls.model_validate_json(raw)


def decode_telemetry(kind: str, raw: bytes) -> MachineTelemetry | RobotTelemetry:
    if kind == "machine":
        return decode(MachineTelemetry, raw)
    if kind == "robot":
        return decode(RobotTelemetry, raw)
    raise ValueError(f"unknown telemetry kind: {kind!r}")


def decode_status(raw: bytes) -> DeviceStatus | None:
    """An empty payload is how a retained status is cleared (device removed) -> None."""
    if not raw:
        return None
    return decode(DeviceStatus, raw)


def decode_event(raw: bytes) -> RouteChanged | MissionAccepted | Arrived:
    return _EVENT_ADAPTER.validate_json(raw)
