# Phase 10a — MQTT Telemetry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every machine and robot becomes its own simulated MQTT device (own connection, own LWT); the api bridges MQTT into the existing WebSocket channel; robots move on the backend and the frontend renders reported poses; disconnects show as `offline`.

**Architecture:** Transport-agnostic device simulation (`simulator/devices.py`, `simulator/fleet.py`) feeds a single `DeviceStateStore` on the api side through one of two transports — `LoopbackTransport` (in-process, default, no broker) or `MqttTransport` (aiomqtt bridge). `DeviceStoreCollector` plugs the store into the existing `CollectorRegistry` → `PipelineRegistry` → 10Hz `simulation_loop`. A separate simulator process (`simulator/mqtt_runner.py`) runs the same Fleet and publishes per device.

**Tech Stack:** Python 3.14 (local) / 3.13 (container), FastAPI, aiomqtt, pydantic v2, pytest + pytest-asyncio, Mosquitto 2, Docker Compose, Next.js + Three.js + Vitest.

**Spec:** `docs/superpowers/specs/2026-12-06-phase10-mqtt-telemetry-design.md` — read §4–§10 before starting.

**Conventions for every task**
- Backend commands run from `apps/backend-sim` with `.venv/Scripts/python.exe -m pytest ...` (Windows, Git Bash). Frontend commands run from repo root with `pnpm --filter @sdf/host-twin ...`.
- `print()` strings must be ASCII only (Windows cp949 console crashes on non-ASCII). Use `ascii(x)` when printing user-supplied ids.
- Never write a performance number anywhere unless it came from a measurement script run in Task 16.
- Commit after each task with the message given. End every commit message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

---

## File map

| File | Status | Responsibility |
|---|---|---|
| `apps/backend-sim/telemetry/__init__.py` | create | package marker |
| `apps/backend-sim/telemetry/topics.py` | create | topic build/parse, id validation |
| `apps/backend-sim/telemetry/codec.py` | create | wire payload models + encode/decode |
| `apps/backend-sim/telemetry/backoff.py` | create | pure exponential backoff |
| `apps/backend-sim/telemetry/reconnect.py` | create | shared reconnect loop |
| `apps/backend-sim/telemetry/store.py` | create | `DeviceStateStore` (offline rules, snapshots) |
| `apps/backend-sim/telemetry/transport.py` | create | `Transport` protocol, `LoopbackTransport` |
| `apps/backend-sim/telemetry/mqtt_transport.py` | create | `MqttTransport` bridge |
| `apps/backend-sim/telemetry/factory.py` | create | env → transport |
| `apps/backend-sim/telemetry/collector.py` | create | `DeviceStoreCollector` |
| `apps/backend-sim/telemetry/snapshot.py` | create | `LatestSnapshot` holder |
| `apps/backend-sim/telemetry/transitions.py` | create | fault enter/leave detection |
| `apps/backend-sim/simulator/devices.py` | create | `MachineDevice`, `RobotDevice` |
| `apps/backend-sim/simulator/fleet.py` | create | `Fleet`, `DEFAULT_ENTITIES`, fault scheduler |
| `apps/backend-sim/simulator/mqtt_runner.py` | create | simulator process (DeviceLink, SimulatorRunner) |
| `apps/backend-sim/simulator/models.py` | modify | `RobotStatus += offline`, `SensorSnapshot.srcTs` |
| `apps/backend-sim/simulator/detail_simulator.py` | modify | drop robot parts, default ids from fleet |
| `apps/backend-sim/simulator/sensor_simulator.py` | delete | replaced by devices/fleet |
| `apps/backend-sim/plugins/simulator_collector.py` | delete | replaced by telemetry/collector |
| `apps/backend-sim/plugins/installed.py` | modify | register `DeviceStoreCollector` |
| `apps/backend-sim/gateway/ws_gateway.py` | modify | entities → transport, positions |
| `apps/backend-sim/agents/agent_b.py` | modify | machine position parameter |
| `apps/backend-sim/agents/orchestrator.py` | modify | read latest snapshot, positions from gateway |
| `apps/backend-sim/main.py` | modify | wire store/transport, new loops |
| `apps/backend-sim/scripts/measure/*.py` | create | stats, e2e latency, disconnect latency |
| `apps/backend-sim/Dockerfile`, `.dockerignore` | create | shared api/simulator image |
| `docker-compose.yml`, `deploy/mosquitto/mosquitto.conf`, `.gitattributes` | create | local stack |
| `packages/types/src/index.ts` | modify | `RobotStatus += offline`, `srcTs?` |
| `apps/host-twin/lib/robotMotion.ts` | create | pure robot motion |
| `apps/host-twin/lib/threeHelpers.ts` | modify | `getRobotMaterial`, `STATUS_COLORS.offline` |
| `apps/host-twin/hooks/useThreeScene.ts` | modify | use robotMotion, offline material, drop `updateRobotPath` |
| `apps/host-twin/hooks/useWebSocket.ts`, `app/page.tsx` | modify | drop `updateRobotPath` |
| `docs/measurements/phase10.md` | create | measurement results |
| `docs/ARCHITECTURE.md`, `HOW_TO_RUN.md` | modify | describe new pipeline |

---

### Task 1: Dependency spike — aiomqtt API, Windows loop, repo plumbing

**Files:**
- Modify: `apps/backend-sim/pyproject.toml`, `apps/backend-sim/uv.lock`
- Create: `.gitattributes`

- [x] **Step 1: Add aiomqtt**

```bash
cd apps/backend-sim && uv add aiomqtt
```
Expected: `pyproject.toml` dependencies gain `aiomqtt>=...`, `uv.lock` updated.

- [x] **Step 2: Verify the aiomqtt names this plan relies on**

```bash
cd apps/backend-sim && .venv/Scripts/python.exe - <<'EOF'
import inspect, aiomqtt
print("version", aiomqtt.__version__)
sig = inspect.signature(aiomqtt.Client.__init__)
for name in ("hostname", "port", "identifier", "keepalive", "will", "clean_session"):
    print(name, name in sig.parameters)
print("Will", inspect.signature(aiomqtt.Will))
print("MqttError", aiomqtt.MqttError)
c = aiomqtt.Client("localhost", identifier="probe")
print("paho attr _client", hasattr(c, "_client"), "socket()", hasattr(c._client, "socket"))
EOF
```
Expected: every line prints `True`; `Will` accepts `(topic, payload, qos, retain)`.
If any name differs: use the installed name everywhere this plan writes `identifier=`, `clean_session=`, `will=`, `aiomqtt.Will(...)`, `client._client.socket()`, and say so in the Task 1 commit message.

- [x] **Step 3: Verify uvicorn uses a Selector loop on Windows under `--reload`**

```bash
cd apps/backend-sim && .venv/Scripts/python.exe -c "import inspect, uvicorn.loops.asyncio as m; print(inspect.getsource(m))"
```
Expected: source shows `SelectorEventLoop` chosen on win32 when `use_subprocess` is true (the `--reload` path). Record the observed rule in the commit message. If not, add to `HOW_TO_RUN.md` in Task 18 that Windows-local MQTT mode must be run via Docker.

- [x] **Step 4: Register the pytest marker**

Append to `apps/backend-sim/pyproject.toml`:

```toml
[tool.pytest.ini_options]
markers = [
    "mqtt: needs a live MQTT broker; set SDF_MQTT_TEST_HOST (run inside docker compose)",
]
```

- [x] **Step 5: Pin LF for files mounted into Linux containers**

Create `.gitattributes` at repo root:

```gitattributes
deploy/** text eol=lf
*.sh text eol=lf
apps/backend-sim/Dockerfile text eol=lf
```

- [x] **Step 6: Baseline still green**

Run: `cd apps/backend-sim && .venv/Scripts/python.exe -m pytest -q`
Expected: `74 passed`.

- [x] **Step 7: Commit**

```bash
git add apps/backend-sim/pyproject.toml apps/backend-sim/uv.lock .gitattributes
git commit -m "chore(phase10): add aiomqtt, mqtt pytest marker, LF for deploy files"
```

---

### Task 2: Topics

**Files:**
- Create: `apps/backend-sim/telemetry/__init__.py` (empty), `apps/backend-sim/telemetry/topics.py`
- Test: `apps/backend-sim/tests/test_topics.py`

- [x] **Step 1: Write the failing test**

```python
import pytest
from telemetry.topics import (
    DeviceTopic, TopicError, bridge_subscriptions, chaos_topic, device_topic,
    entities_topic, parse_device_topic, validate_id,
)


def test_device_topic_round_trip():
    topic = device_topic("local", "robot", "R1", "telemetry")
    assert topic == "sdf/local/robot/R1/telemetry"
    assert parse_device_topic(topic) == DeviceTopic("local", "robot", "R1", "telemetry")


@pytest.mark.parametrize("topic", [
    "sdf/local/robot/R1",                # too few levels
    "sdf/local/robot/R1/telemetry/x",    # too many levels
    "xyz/local/robot/R1/telemetry",      # wrong root
    "sdf/local/drone/R1/telemetry",      # unknown kind
    "sdf/local/robot/R1/selfie",         # unknown channel
    "sdf/local/robot//telemetry",        # empty id
])
def test_parse_rejects_malformed_topics(topic):
    with pytest.raises(TopicError):
        parse_device_topic(topic)


@pytest.mark.parametrize("bad", ["", "a/b", "a+b", "a#"])
def test_validate_id_rejects_mqtt_special_characters(bad):
    with pytest.raises(TopicError):
        validate_id(bad)


def test_device_topic_validates_id():
    with pytest.raises(TopicError):
        device_topic("local", "machine", "M/1", "status")


def test_fixed_topics():
    assert entities_topic("local") == "sdf/local/fleet/entities"
    assert chaos_topic("local") == "sdf/local/sim/chaos"
    assert bridge_subscriptions("local") == [
        "sdf/local/+/+/telemetry",
        "sdf/local/+/+/status",
        "sdf/local/+/+/event",
    ]
```

- [x] **Step 2: Run to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_topics.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'telemetry'`.

- [x] **Step 3: Implement**

`apps/backend-sim/telemetry/topics.py`:

```python
"""MQTT topic layout (spec section 5): sdf/{site}/{kind}/{device_id}/{channel}."""
from dataclasses import dataclass

KINDS = ("machine", "robot")
DEVICE_CHANNELS = ("telemetry", "status", "event", "cmd")
BRIDGE_CHANNELS = ("telemetry", "status", "event")
_FORBIDDEN = frozenset("/+#")


class TopicError(ValueError):
    pass


@dataclass(frozen=True)
class DeviceTopic:
    site: str
    kind: str
    device_id: str
    channel: str


def validate_id(device_id: str) -> str:
    if not device_id or any(ch in _FORBIDDEN for ch in device_id):
        raise TopicError(f"device id not usable as a topic level: {device_id!r}")
    return device_id


def device_topic(site: str, kind: str, device_id: str, channel: str) -> str:
    if kind not in KINDS:
        raise TopicError(f"unknown kind: {kind!r}")
    if channel not in DEVICE_CHANNELS:
        raise TopicError(f"unknown channel: {channel!r}")
    return f"sdf/{site}/{kind}/{validate_id(device_id)}/{channel}"


def parse_device_topic(topic: str) -> DeviceTopic:
    parts = topic.split("/")
    if len(parts) != 5 or parts[0] != "sdf":
        raise TopicError(f"not a device topic: {topic!r}")
    _, site, kind, device_id, channel = parts
    if kind not in KINDS or channel not in DEVICE_CHANNELS or not device_id:
        raise TopicError(f"not a device topic: {topic!r}")
    return DeviceTopic(site, kind, device_id, channel)


def entities_topic(site: str) -> str:
    return f"sdf/{site}/fleet/entities"


def chaos_topic(site: str) -> str:
    return f"sdf/{site}/sim/chaos"


def bridge_subscriptions(site: str) -> list[str]:
    return [f"sdf/{site}/+/+/{channel}" for channel in BRIDGE_CHANNELS]
```

- [x] **Step 4: Run to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_topics.py -v`
Expected: all PASS.

- [x] **Step 5: Commit**

```bash
git add apps/backend-sim/telemetry apps/backend-sim/tests/test_topics.py
git commit -m "feat(telemetry): add MQTT topic layout and id validation"
```

---

### Task 3: Wire payload codec + snapshot model additions

**Files:**
- Create: `apps/backend-sim/telemetry/codec.py`
- Modify: `apps/backend-sim/simulator/models.py`
- Test: `apps/backend-sim/tests/test_codec.py`

- [x] **Step 1: Write the failing test**

```python
import pytest
from simulator.models import RobotState, SensorSnapshot
from telemetry.codec import (
    Arrived, ChaosCommand, DeviceStatus, DispatchCmd, FleetEntities, FleetEntity,
    MachineTelemetry, MissionAccepted, RobotTelemetry, RouteChanged,
    decode, decode_event, decode_status, decode_telemetry, encode,
)


def test_machine_telemetry_round_trip():
    t = MachineTelemetry(ts=1, seq=2, vibration=40.0, temperature=60.0, current=10.0, status="normal")
    assert decode_telemetry("machine", encode(t)) == t


def test_robot_telemetry_round_trip():
    t = RobotTelemetry(ts=1, seq=2, x=1.5, y=2.5, heading=90.0, status="idle")
    assert decode_telemetry("robot", encode(t)) == t


def test_device_never_reports_offline_itself():
    raw = b'{"ts":1,"seq":1,"x":0,"y":0,"heading":0,"status":"offline"}'
    with pytest.raises(ValueError):
        decode_telemetry("robot", raw)


def test_missing_field_rejected():
    with pytest.raises(ValueError):
        decode_telemetry("machine", b'{"ts":1,"seq":1}')


def test_invalid_json_rejected():
    with pytest.raises(ValueError):
        decode_telemetry("machine", b"not json")


def test_status_round_trip_and_empty_payload_means_cleared():
    s = DeviceStatus(state="offline", ts=5, reason="lwt")
    assert decode_status(encode(s)) == s
    assert decode_status(b"") is None


@pytest.mark.parametrize("event", [
    RouteChanged(ts=1, pathType="idle_patrol", waypoints=[[0, 0], [4, 0]]),
    MissionAccepted(ts=1, missionId="m-1"),
    Arrived(ts=1, missionId="m-1"),
])
def test_events_decode_by_discriminator(event):
    assert decode_event(encode(event)) == event


def test_unknown_event_type_rejected():
    with pytest.raises(ValueError):
        decode_event(b'{"type":"selfie","ts":1}')


def test_control_payloads_round_trip():
    ents = FleetEntities(ts=1, entities=[FleetEntity(id="M1", kind="machine", x=1, z=2)])
    assert decode(FleetEntities, encode(ents)) == ents
    cmd = DispatchCmd(missionId="m-1", targetMachineId="M1", path=[[0, 0]], issuedAt=3)
    assert decode(DispatchCmd, encode(cmd)) == cmd
    chaos = ChaosCommand(deviceId="R1", action="crash")
    assert decode(ChaosCommand, encode(chaos)) == chaos


def test_snapshot_accepts_offline_robot_and_src_ts():
    snap = SensorSnapshot(
        ts=1, machines={},
        robots={"R1": RobotState(x=0, y=0, heading=0, status="offline")},
        srcTs={"R1": 123},
    )
    assert snap.model_dump()["srcTs"] == {"R1": 123}


def test_snapshot_src_ts_defaults_to_empty():
    assert SensorSnapshot(ts=1, machines={}, robots={}).srcTs == {}
```

- [x] **Step 2: Run to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_codec.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'telemetry.codec'`.

- [x] **Step 3: Implement codec**

`apps/backend-sim/telemetry/codec.py`:

```python
"""Wire payloads for the device topics (spec section 5). LoopbackTransport passes these same
models in-process, so both transports feed DeviceStateStore identical types."""
from typing import Annotated, Literal, Union
from pydantic import BaseModel, Field, TypeAdapter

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


class DispatchCmd(BaseModel):
    type: Literal["dispatch"] = "dispatch"
    missionId: str
    targetMachineId: str
    path: list[list[float]]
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
    return decode(MachineTelemetry if kind == "machine" else RobotTelemetry, raw)


def decode_status(raw: bytes) -> DeviceStatus | None:
    """An empty payload is how a retained status is cleared (device removed) -> None."""
    if not raw:
        return None
    return decode(DeviceStatus, raw)


def decode_event(raw: bytes) -> RouteChanged | MissionAccepted | Arrived:
    return _EVENT_ADAPTER.validate_json(raw)
```

- [x] **Step 4: Extend the snapshot models**

In `apps/backend-sim/simulator/models.py` change:

```python
RobotStatus = Literal["idle", "moving", "dispatched", "arrived"]
```
to
```python
RobotStatus = Literal["idle", "moving", "dispatched", "arrived", "offline"]
```
and change `SensorSnapshot` to:

```python
class SensorSnapshot(BaseModel):
    ts: int               # unix ms
    machines: Dict[str, MachineState]
    robots: Dict[str, RobotState]
    srcTs: Dict[str, int] = {}  # device id -> last telemetry publish time (unix ms); measurement (a)
```

- [x] **Step 5: Run to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_codec.py tests/test_models.py -v`
Expected: all PASS.

- [x] **Step 6: Commit**

```bash
git add apps/backend-sim/telemetry/codec.py apps/backend-sim/simulator/models.py apps/backend-sim/tests/test_codec.py
git commit -m "feat(telemetry): add wire payload codec, offline robot status, srcTs"
```

---

### Task 4: Backoff and shared reconnect loop

**Files:**
- Create: `apps/backend-sim/telemetry/backoff.py`, `apps/backend-sim/telemetry/reconnect.py`
- Test: `apps/backend-sim/tests/test_backoff.py`, `apps/backend-sim/tests/test_reconnect.py`

- [x] **Step 1: Write the failing tests**

`tests/test_backoff.py`:

```python
import pytest
from telemetry.backoff import backoff_delay


@pytest.mark.parametrize("attempt,expected", [(0, 1.0), (1, 2.0), (2, 4.0), (4, 16.0), (5, 30.0), (20, 30.0)])
def test_doubles_then_caps_without_jitter(attempt, expected):
    assert backoff_delay(attempt, rand=lambda: 0.5) == pytest.approx(expected)


def test_jitter_bounds():
    assert backoff_delay(3, rand=lambda: 0.0) == pytest.approx(8.0 * 0.8)
    assert backoff_delay(3, rand=lambda: 1.0) == pytest.approx(8.0 * 1.2)
```

`tests/test_reconnect.py`:

```python
import asyncio
import pytest
from telemetry.reconnect import reconnect_forever


class Boom(Exception):
    pass


@pytest.mark.asyncio
async def test_retries_with_growing_delay_and_resets_after_connect():
    delays: list[float] = []
    calls = {"n": 0}
    stop = {"flag": False}

    async def session(connected):
        calls["n"] += 1
        if calls["n"] == 3:
            connected()          # third attempt connects, then drops
        raise Boom("down")

    async def fake_sleep(d):
        delays.append(d)
        if len(delays) == 4:
            stop["flag"] = True

    retries = []
    await reconnect_forever(
        session, label="t", errors=(Boom,), sleep=fake_sleep, rand=lambda: 0.5,
        on_retry=lambda: retries.append(1), should_stop=lambda: stop["flag"],
    )
    # attempts: fail(1s) fail(2s) connect+drop -> reset (1s) fail(2s) -> stop
    assert delays == [1.0, 2.0, 1.0, 2.0]
    assert len(retries) == 4


@pytest.mark.asyncio
async def test_session_returning_normally_also_reconnects():
    stop = {"flag": False}
    seen = []

    async def session(connected):
        seen.append(1)

    async def fake_sleep(d):
        stop["flag"] = True

    await reconnect_forever(session, label="t", errors=(Boom,), sleep=fake_sleep,
                            rand=lambda: 0.5, should_stop=lambda: stop["flag"])
    assert seen == [1]


@pytest.mark.asyncio
async def test_unlisted_errors_propagate():
    async def session(connected):
        raise KeyError("bug")

    with pytest.raises(KeyError):
        await reconnect_forever(session, label="t", errors=(Boom,), sleep=asyncio.sleep)


@pytest.mark.asyncio
async def test_cancellation_stops_the_loop():
    async def session(connected):
        await asyncio.sleep(10)

    task = asyncio.create_task(reconnect_forever(session, label="t", errors=(Boom,)))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
```

- [x] **Step 2: Run to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_backoff.py tests/test_reconnect.py -v`
Expected: FAIL — module not found.

- [x] **Step 3: Implement**

`telemetry/backoff.py`:

```python
import random
from typing import Callable


def backoff_delay(
    attempt: int,
    base: float = 1.0,
    cap: float = 30.0,
    jitter: float = 0.2,
    rand: Callable[[], float] = random.random,
) -> float:
    """attempt 0 -> ~1s, doubling up to `cap`, then +/- `jitter` so many clients
    reconnecting after a broker restart do not stampede in lockstep."""
    raw = min(cap, base * (2 ** attempt))
    return raw * (1 - jitter + 2 * jitter * rand())
```

`telemetry/reconnect.py`:

```python
import asyncio
import random
from typing import Awaitable, Callable

from telemetry.backoff import backoff_delay

Session = Callable[[Callable[[], None]], Awaitable[None]]


async def reconnect_forever(
    session: Session,
    *,
    label: str,
    errors: tuple[type[BaseException], ...],
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    rand: Callable[[], float] = random.random,
    on_retry: Callable[[], None] | None = None,
    should_stop: Callable[[], bool] = lambda: False,
) -> None:
    """Run `session` until `should_stop()`; reconnect with exponential backoff.

    `session(connected)` must call `connected()` once the connection is up, which resets
    the backoff. Only `errors` are treated as connection failures; anything else is a bug
    and propagates. One loop in one task -- retries never spawn new tasks.
    """
    attempt = 0

    def connected() -> None:
        nonlocal attempt
        attempt = 0

    while not should_stop():
        try:
            await session(connected)
            reason = "session ended"
        except errors as e:
            reason = f"{type(e).__name__}: {e}"
        if should_stop():
            return
        delay = backoff_delay(attempt, rand=rand)
        attempt += 1
        print(f"[{label}] disconnected ({ascii(reason)}); retry in {delay:.1f}s", flush=True)
        if on_retry is not None:
            on_retry()
        await sleep(delay)
```

- [x] **Step 4: Run to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_backoff.py tests/test_reconnect.py -v`
Expected: all PASS.

- [x] **Step 5: Commit**

```bash
git add apps/backend-sim/telemetry/backoff.py apps/backend-sim/telemetry/reconnect.py apps/backend-sim/tests/test_backoff.py apps/backend-sim/tests/test_reconnect.py
git commit -m "feat(telemetry): add jittered backoff and shared reconnect loop"
```

---

### Task 5: DeviceStateStore

**Files:**
- Create: `apps/backend-sim/telemetry/store.py`
- Test: `apps/backend-sim/tests/test_device_store.py`

- [x] **Step 1: Write the failing test**

```python
from telemetry.codec import DeviceStatus, MachineTelemetry, RobotTelemetry, RouteChanged
from telemetry.store import DeviceStateStore


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def machine(ts=1, status="normal"):
    return MachineTelemetry(ts=ts, seq=1, vibration=40, temperature=60, current=10, status=status)


def robot(ts=1, x=1.0, y=2.0, status="idle"):
    return RobotTelemetry(ts=ts, seq=1, x=x, y=y, heading=0, status=status)


def make(stale=1.0):
    clock = Clock()
    store = DeviceStateStore(stale_sec=stale, clock=clock)
    store.set_known_devices({"M1": "machine", "R1": "robot"})
    return store, clock


def test_unknown_device_is_ignored_and_counted():                      # rule 1
    store, _ = make()
    store.on_telemetry("machine", "M9", machine())
    store.on_telemetry("robot", "M1", robot())  # known id, wrong kind
    assert store.machine_states() == {}
    assert store.unknown_device_msgs == 2


def test_known_but_never_heard_is_omitted():                           # rule 2
    store, _ = make()
    assert store.machine_states() == {}
    assert store.robots_snapshot() == {}


def test_reported_status_passes_through():                             # rule 5
    store, _ = make()
    store.on_telemetry("machine", "M1", machine(status="fault"))
    assert store.machine_states()["M1"].status == "fault"


def test_offline_status_after_telemetry_marks_offline():               # rule 3
    store, _ = make()
    store.on_telemetry("robot", "R1", robot(x=3, y=4))
    store.on_status("robot", "R1", DeviceStatus(state="offline", ts=2, reason="lwt"))
    r = store.robots_snapshot()["R1"]
    assert (r.status, r.x, r.y) == ("offline", 3, 4)  # frozen at last pose


def test_stale_telemetry_marks_offline():                              # rule 4
    store, clock = make(stale=1.0)
    store.on_telemetry("machine", "M1", machine())
    clock.now += 1.0
    assert store.machine_states()["M1"].status == "normal"  # boundary: not yet stale
    clock.now += 0.01
    assert store.machine_states()["M1"].status == "offline"


def test_fresh_telemetry_recovers_but_online_status_alone_does_not():
    store, clock = make()
    store.on_telemetry("robot", "R1", robot())
    store.on_status("robot", "R1", DeviceStatus(state="offline", ts=2, reason="lwt"))
    store.on_status("robot", "R1", DeviceStatus(state="online", ts=3, reason="connect"))
    assert store.robots_snapshot()["R1"].status == "offline"
    store.on_telemetry("robot", "R1", robot(ts=4))
    assert store.robots_snapshot()["R1"].status == "idle"


def test_cleared_status_is_ignored():
    store, _ = make()
    store.on_telemetry("robot", "R1", robot())
    store.on_status("robot", "R1", None)
    assert store.robots_snapshot()["R1"].status == "idle"


def test_removing_a_device_drops_its_state_and_keeps_others():
    store, _ = make()
    store.on_telemetry("machine", "M1", machine())
    store.on_telemetry("robot", "R1", robot())
    store.set_known_devices({"R1": "robot"})
    assert store.machine_states() == {}
    assert "R1" in store.robots_snapshot()
    assert store.machine_ids == []


def test_src_ts_and_counts():
    store, clock = make()
    store.on_telemetry("machine", "M1", machine(ts=11))
    store.on_telemetry("robot", "R1", robot(ts=22))
    assert store.src_ts() == {"M1": 11, "R1": 22}
    assert store.counts() == {"devices_online": 2, "devices_offline": 0}
    clock.now += 5
    assert store.counts() == {"devices_online": 0, "devices_offline": 2}


def test_robot_path_detail_from_route():
    store, _ = make()
    assert store.robot_path_detail("R1") is None
    store.on_telemetry("robot", "R1", robot(x=5, y=6))
    store.on_event("robot", "R1", RouteChanged(ts=1, pathType="idle_patrol", waypoints=[[5, 6], [9, 6]]))
    assert store.robot_path_detail("R1") == {
        "robotId": "R1",
        "currentPos": [5.0, 6.0],
        "recommendedPath": [[5.0, 6.0], [9.0, 6.0]],
        "targetEntityId": None,
        "eta": 0.0,
        "pathType": "idle_patrol",
    }
    assert store.robot_path_detail("M1") is None
```

- [x] **Step 2: Run to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_device_store.py -v`
Expected: FAIL — module not found.

- [x] **Step 3: Implement**

`telemetry/store.py`:

```python
import time
from dataclasses import dataclass
from typing import Callable

from simulator.models import MachineState, RobotState
from telemetry.codec import DeviceStatus, MachineTelemetry, RobotTelemetry, RouteChanged


@dataclass
class _Device:
    kind: str
    telemetry: MachineTelemetry | RobotTelemetry | None = None
    rx_at: float | None = None          # api receive time (monotonic) of the last telemetry
    offline_reported: bool = False      # an "offline" status arrived after the last telemetry
    route: RouteChanged | None = None


class DeviceStateStore:
    """Single source of truth for device state on the api side (spec section 6.1).

    Both transports call on_telemetry/on_status/on_event, so offline detection lives
    here once. Staleness uses the api's own monotonic receive time, never device clocks.
    """

    def __init__(self, stale_sec: float = 1.0, clock: Callable[[], float] = time.monotonic):
        self._stale_sec = stale_sec
        self._clock = clock
        self._devices: dict[str, _Device] = {}
        self.unknown_device_msgs = 0

    def set_known_devices(self, kinds: dict[str, str]) -> None:
        kept: dict[str, _Device] = {}
        for device_id, kind in kinds.items():
            existing = self._devices.get(device_id)
            kept[device_id] = existing if existing is not None and existing.kind == kind else _Device(kind=kind)
        self._devices = kept

    def _known(self, kind: str, device_id: str) -> _Device | None:
        dev = self._devices.get(device_id)
        if dev is None or dev.kind != kind:
            self.unknown_device_msgs += 1
            return None
        return dev

    def on_telemetry(self, kind: str, device_id: str, telemetry: MachineTelemetry | RobotTelemetry) -> None:
        dev = self._known(kind, device_id)
        if dev is None:
            return
        dev.telemetry = telemetry
        dev.rx_at = self._clock()
        dev.offline_reported = False

    def on_status(self, kind: str, device_id: str, status: DeviceStatus | None) -> None:
        dev = self._known(kind, device_id)
        if dev is None or status is None:
            return
        if status.state == "offline":
            dev.offline_reported = True
        # "online" alone never revives a device -- only fresh telemetry does (rule 5).

    def on_event(self, kind: str, device_id: str, event) -> None:
        dev = self._known(kind, device_id)
        if dev is None:
            return
        if isinstance(event, RouteChanged):
            dev.route = event

    def _is_offline(self, dev: _Device) -> bool:
        return dev.offline_reported or self._clock() - dev.rx_at > self._stale_sec

    def _heard(self, kind: str):
        for device_id, dev in self._devices.items():
            if dev.kind == kind and dev.telemetry is not None:
                yield device_id, dev

    @property
    def machine_ids(self) -> list[str]:
        return [d for d, dev in self._devices.items() if dev.kind == "machine"]

    def machine_states(self) -> dict[str, MachineState]:
        out: dict[str, MachineState] = {}
        for device_id, dev in self._heard("machine"):
            t = dev.telemetry
            out[device_id] = MachineState(
                vibration=t.vibration, temperature=t.temperature, current=t.current,
                status="offline" if self._is_offline(dev) else t.status,
            )
        return out

    def robots_snapshot(self) -> dict[str, RobotState]:
        out: dict[str, RobotState] = {}
        for device_id, dev in self._heard("robot"):
            t = dev.telemetry
            out[device_id] = RobotState(
                x=t.x, y=t.y, heading=t.heading,
                status="offline" if self._is_offline(dev) else t.status,
            )
        return out

    def src_ts(self) -> dict[str, int]:
        return {d: dev.telemetry.ts for d, dev in self._devices.items() if dev.telemetry is not None}

    def robot_path_detail(self, robot_id: str) -> dict | None:
        dev = self._devices.get(robot_id)
        if dev is None or dev.kind != "robot" or dev.telemetry is None or dev.route is None:
            return None
        return {
            "robotId": robot_id,
            "currentPos": [dev.telemetry.x, dev.telemetry.y],
            "recommendedPath": dev.route.waypoints,
            "targetEntityId": dev.route.targetEntityId,
            "eta": dev.route.eta,
            "pathType": dev.route.pathType,
        }

    def counts(self) -> dict[str, int]:
        online = sum(
            1 for dev in self._devices.values()
            if dev.telemetry is not None and not self._is_offline(dev)
        )
        return {"devices_online": online, "devices_offline": len(self._devices) - online}
```

- [x] **Step 4: Run to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_device_store.py -v`
Expected: all PASS.

- [x] **Step 5: Commit**

```bash
git add apps/backend-sim/telemetry/store.py apps/backend-sim/tests/test_device_store.py
git commit -m "feat(telemetry): add DeviceStateStore with stale + LWT offline rules"
```

---

### Task 6: Simulated devices

**Files:**
- Create: `apps/backend-sim/simulator/devices.py`
- Test: `apps/backend-sim/tests/test_devices.py`

- [x] **Step 1: Write the failing test**

```python
import random
import pytest
from simulator.devices import MachineDevice, RobotDevice, patrol_route
from telemetry.codec import RouteChanged


def test_machine_normal_ranges_and_seq():
    m = MachineDevice("M1", (3.0, 3.0), random.Random(1))
    for i in range(1, 6):
        t = m.tick(now=1000.0 + i, dt=0.1)
        assert t.seq == i
        assert t.status == "normal"
        assert 20 <= t.vibration <= 80 and 40 <= t.temperature <= 90 and 5 <= t.current <= 30
    assert t.ts == int((1000.0 + 5) * 1000)


def test_machine_fault_window():
    m = MachineDevice("M1", (3.0, 3.0), random.Random(1))
    m.start_fault(now=10.0, duration=30.0)
    t = m.tick(now=20.0, dt=0.1)
    assert t.status == "fault" and 120 <= t.vibration <= 200
    assert m.is_faulted(39.9)
    assert not m.is_faulted(40.0)
    assert m.tick(now=40.0, dt=0.1).status == "normal"


def test_patrol_route_rules():
    assert patrol_route("R2", (5.0, 5.0)) == [(5, 5), (9, 5), (9, 9), (5, 9), (5, 5)]   # default robot at default home
    assert patrol_route("R2", (1.0, 1.0)) == [(1, 1), (5, 1), (5, 5), (1, 5)]          # moved default robot -> square
    assert patrol_route("R9", (2.0, 3.0)) == [(2, 3), (6, 3), (6, 7), (2, 7)]          # custom robot -> square


def test_robot_emits_route_on_creation():
    r = RobotDevice("R2", (5.0, 5.0), now=0.0)
    events = r.drain_events()
    assert len(events) == 1 and isinstance(events[0], RouteChanged)
    assert events[0].pathType == "idle_patrol"
    assert events[0].waypoints == [[5, 5], [9, 5], [9, 9], [5, 9], [5, 5]]
    assert r.drain_events() == []


def test_robot_patrols_at_half_unit_per_second():
    r = RobotDevice("R2", (5.0, 5.0), now=0.0)
    t = None
    for i in range(1, 9):
        t = r.tick(now=float(i), dt=1.0)
    assert (t.x, t.y, t.heading, t.status) == (9.0, 5.0, 0.0, "idle")
    t = r.tick(now=9.0, dt=1.0)
    assert (t.x, t.y, t.heading) == (9.0, 5.5, 90.0)


def test_robot_patrol_loops():
    r = RobotDevice("R2", (5.0, 5.0), now=0.0)
    for i in range(1, 34):          # perimeter 16 units = 32s, then 1s more
        t = r.tick(now=float(i), dt=1.0)
    assert (t.x, t.y) == (5.5, 5.0)


def test_degenerate_route_does_not_spin_forever():
    r = RobotDevice("R9", (0.0, 0.0), now=0.0)
    r._waypoints = [(0.0, 0.0), (0.0, 0.0)]   # all points identical
    r._index = 0
    t = r.tick(now=1.0, dt=1.0)
    assert (t.x, t.y) == (0.0, 0.0)


def test_set_home_relocates_and_restarts_patrol():
    r = RobotDevice("R9", (0.0, 0.0), now=0.0)
    r.drain_events()
    r.tick(now=1.0, dt=1.0)
    r.set_home((10.0, 10.0), now=2.0)
    assert (r.x, r.y) == (10.0, 10.0)
    (ev,) = r.drain_events()
    assert ev.waypoints[0] == [10, 10]
    r.set_home((10.0, 10.0), now=3.0)   # unchanged home -> no new route
    assert r.drain_events() == []


def test_route_event_can_be_regenerated_for_reconnects():
    r = RobotDevice("R2", (5.0, 5.0), now=0.0)
    first = r.drain_events()[0]
    again = r.route_event(now=7.0)
    assert again.waypoints == first.waypoints and again.ts == 7000
```

- [x] **Step 2: Run to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_devices.py -v`
Expected: FAIL — module not found.

- [x] **Step 3: Implement**

`simulator/devices.py`:

```python
"""Transport-agnostic simulated devices. Time is always injected (`now` = unix seconds,
`dt` = seconds since the previous tick) so behaviour is deterministic under test."""
import math
import random

from telemetry.codec import MachineTelemetry, RobotTelemetry, RouteChanged

ROBOT_SPEED = 0.5  # units/s -- same as the frontend's former client-side patrol speed

# Moved from apps/host-twin/hooks/useThreeScene.ts DEFAULT_PATROLS (spec section 7).
DEFAULT_PATROLS: dict[str, list[tuple[float, float]]] = {
    "R1": [(10, 10), (14, 10), (14, 14), (10, 14), (6, 14), (6, 10), (6, 6), (10, 6), (10, 10)],
    "R2": [(5, 5), (9, 5), (9, 9), (5, 9), (5, 5)],
    "R3": [(15, 5), (19, 5), (19, 9), (15, 9), (15, 14), (19, 14), (19, 5)],
}
DEFAULT_ROBOT_HOMES: dict[str, tuple[float, float]] = {"R1": (10.0, 10.0), "R2": (5.0, 5.0), "R3": (15.0, 5.0)}


def _ms(now: float) -> int:
    return int(now * 1000)


def patrol_route(robot_id: str, home: tuple[float, float]) -> list[tuple[float, float]]:
    if DEFAULT_ROBOT_HOMES.get(robot_id) == home:
        return list(DEFAULT_PATROLS[robot_id])
    x, z = home
    return [(x, z), (x + 4, z), (x + 4, z + 4), (x, z + 4)]


class MachineDevice:
    kind = "machine"

    def __init__(self, device_id: str, home: tuple[float, float], rng: random.Random):
        self.id = device_id
        self.home = home
        self._rng = rng
        self._seq = 0
        self._fault_until: float | None = None

    def start_fault(self, now: float, duration: float) -> None:
        self._fault_until = now + duration

    def is_faulted(self, now: float) -> bool:
        return self._fault_until is not None and now < self._fault_until

    def tick(self, now: float, dt: float) -> MachineTelemetry:
        self._seq += 1
        u = self._rng.uniform
        if self.is_faulted(now):
            status, vib, temp, cur = "fault", u(120, 200), u(110, 150), u(40, 60)
        else:
            status, vib, temp, cur = "normal", u(20, 80), u(40, 90), u(5, 30)
        return MachineTelemetry(
            ts=_ms(now), seq=self._seq, vibration=round(vib, 2),
            temperature=round(temp, 2), current=round(cur, 2), status=status,
        )


class RobotDevice:
    kind = "robot"

    def __init__(self, device_id: str, home: tuple[float, float], now: float):
        self.id = device_id
        self.home = home
        self.x, self.y = home
        self.heading = 0.0
        self.status = "idle"
        self._seq = 0
        self._events: list = []
        self._waypoints: list[tuple[float, float]] = []
        self._index = 0
        self._path_type = "idle_patrol"
        self._target: str | None = None
        self._start_patrol(now)

    def _start_patrol(self, now: float) -> None:
        self._waypoints = patrol_route(self.id, self.home)
        self._index = 0
        self._path_type = "idle_patrol"
        self._target = None
        self.status = "idle"
        self._events.append(self.route_event(now))

    def route_event(self, now: float) -> RouteChanged:
        return RouteChanged(
            ts=_ms(now), pathType=self._path_type,
            waypoints=[[x, y] for x, y in self._waypoints],
            targetEntityId=self._target, eta=0.0,
        )

    def set_home(self, home: tuple[float, float], now: float) -> None:
        if home == self.home:
            return
        self.home = home
        self.x, self.y = home
        self._start_patrol(now)

    def drain_events(self) -> list:
        events, self._events = self._events, []
        return events

    def tick(self, now: float, dt: float) -> RobotTelemetry:
        self._seq += 1
        self._advance(ROBOT_SPEED * dt, now)
        return RobotTelemetry(
            ts=_ms(now), seq=self._seq, x=round(self.x, 2), y=round(self.y, 2),
            heading=round(self.heading, 1), status=self.status,
        )

    def _advance(self, step: float, now: float) -> None:
        # Bounded loop: a route whose points coincide must not spin forever.
        for _ in range(len(self._waypoints) + 1):
            if step <= 0 or not self._waypoints:
                return
            tx, ty = self._waypoints[self._index]
            dx, dy = tx - self.x, ty - self.y
            dist = math.hypot(dx, dy)
            if dist > 0:
                self.heading = math.degrees(math.atan2(dy, dx)) % 360
            if dist <= step:
                self.x, self.y = tx, ty
                step -= dist
                self._index += 1
                if self._index >= len(self._waypoints):
                    self._index = 0
            else:
                self.x += dx / dist * step
                self.y += dy / dist * step
                return
```

- [x] **Step 4: Run to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_devices.py -v`
Expected: all PASS.

- [x] **Step 5: Commit**

```bash
git add apps/backend-sim/simulator/devices.py apps/backend-sim/tests/test_devices.py
git commit -m "feat(simulator): add transport-agnostic machine and patrolling robot devices"
```

---

### Task 7: Fleet (reconcile + fault scheduler)

**Files:**
- Create: `apps/backend-sim/simulator/fleet.py`
- Test: `apps/backend-sim/tests/test_fleet.py`

- [x] **Step 1: Write the failing test**

```python
from simulator.fleet import DEFAULT_ENTITIES, Fleet
from telemetry.codec import FleetEntity, RouteChanged


def ent(id, kind, x=0.0, z=0.0):
    return FleetEntity(id=id, kind=kind, x=x, z=z)


def test_default_entities_match_previous_layout():
    assert [(e.id, e.kind, e.x, e.z) for e in DEFAULT_ENTITIES] == [
        ("M1", "machine", 3.0, 3.0), ("M2", "machine", 7.0, 3.0), ("M3", "machine", 12.0, 3.0),
        ("M4", "machine", 3.0, 12.0), ("M5", "machine", 12.0, 12.0),
        ("R1", "robot", 10.0, 10.0), ("R2", "robot", 5.0, 5.0), ("R3", "robot", 15.0, 5.0),
    ]


def test_reconcile_add_remove_and_kind_change():
    f = Fleet(seed=1, now=0.0)
    added, removed = f.reconcile([ent("M1", "machine"), ent("X", "robot")], now=0.0)
    assert sorted(added) == ["M1", "X"] and removed == []
    added, removed = f.reconcile([ent("X", "machine")], now=1.0)
    assert sorted(removed) == ["M1", "X"]   # X changed kind -> removed and re-added
    assert added == ["X"]
    assert f.devices["X"].kind == "machine"


def test_reconcile_moves_existing_devices_without_recreating():
    f = Fleet(seed=1, now=0.0)
    f.reconcile([ent("R9", "robot", 0, 0), ent("M1", "machine", 1, 1)], now=0.0)
    robot = f.devices["R9"]
    added, removed = f.reconcile([ent("R9", "robot", 8, 8), ent("M1", "machine", 2, 2)], now=1.0)
    assert added == [] and removed == []
    assert f.devices["R9"] is robot and (robot.x, robot.y) == (8.0, 8.0)
    assert f.devices["M1"].home == (2.0, 2.0)


def test_tick_returns_one_telemetry_per_device():
    f = Fleet(seed=1, now=0.0)
    f.reconcile(DEFAULT_ENTITIES, now=0.0)
    out = f.tick(now=0.1, dt=0.1)
    assert sorted(did for _, did, _ in out) == ["M1", "M2", "M3", "M4", "M5", "R1", "R2", "R3"]


def test_drain_events_yields_robot_routes():
    f = Fleet(seed=1, now=0.0)
    f.reconcile(DEFAULT_ENTITIES, now=0.0)
    events = f.drain_events()
    assert sorted(did for _, did, _ in events) == ["R1", "R2", "R3"]
    assert all(isinstance(ev, RouteChanged) for _, _, ev in events)
    assert f.route_event("R1", now=5.0).ts == 5000
    assert f.route_event("M1", now=5.0) is None


def test_fault_scheduler_one_machine_at_a_time():
    f = Fleet(seed=1, now=0.0, fault_interval=(10.0, 10.0), fault_duration=5.0)
    f.reconcile([ent("M1", "machine"), ent("M2", "machine")], now=0.0)

    def faulted(now):
        return [did for _, did, t in f.tick(now=now, dt=0.1) if t.status == "fault"]

    assert faulted(9.9) == []
    first = faulted(10.0)
    assert len(first) == 1
    assert faulted(14.9) == first
    assert faulted(15.0) == []        # cleared; next fault scheduled 10s later
    assert faulted(24.9) == []
    assert len(faulted(25.0)) == 1


def test_removed_faulted_machine_releases_scheduler():
    f = Fleet(seed=1, now=0.0, fault_interval=(1.0, 1.0), fault_duration=100.0)
    f.reconcile([ent("M1", "machine")], now=0.0)
    f.tick(now=1.0, dt=0.1)
    f.reconcile([ent("M2", "machine")], now=2.0)
    f.tick(now=2.0, dt=0.1)            # notices M1 is gone, schedules next at 3.0
    out = f.tick(now=3.0, dt=0.1)
    assert [t.status for _, _, t in out] == ["fault"]
```

- [x] **Step 2: Run to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_fleet.py -v`
Expected: FAIL — module not found.

- [x] **Step 3: Implement**

`simulator/fleet.py`:

```python
import random

from simulator.devices import MachineDevice, RobotDevice
from telemetry.codec import FleetEntity, MachineTelemetry, RobotTelemetry, RouteChanged

DEFAULT_ENTITIES: list[FleetEntity] = [
    FleetEntity(id="M1", kind="machine", x=3.0, z=3.0),
    FleetEntity(id="M2", kind="machine", x=7.0, z=3.0),
    FleetEntity(id="M3", kind="machine", x=12.0, z=3.0),
    FleetEntity(id="M4", kind="machine", x=3.0, z=12.0),
    FleetEntity(id="M5", kind="machine", x=12.0, z=12.0),
    FleetEntity(id="R1", kind="robot", x=10.0, z=10.0),
    FleetEntity(id="R2", kind="robot", x=5.0, z=5.0),
    FleetEntity(id="R3", kind="robot", x=15.0, z=5.0),
]

Device = MachineDevice | RobotDevice


class Fleet:
    """All simulated devices plus the fleet-wide fault scheduler. The scheduler keeps the
    previous rule (one machine at a time, 60-120s apart, 30s long) so moving fault
    injection out of the api does not multiply agent-chain (LLM) runs."""

    def __init__(self, seed: int, now: float,
                 fault_interval: tuple[float, float] = (60.0, 120.0), fault_duration: float = 30.0):
        self._rng = random.Random(seed)
        self._devices: dict[str, Device] = {}
        self._fault_interval = fault_interval
        self._fault_duration = fault_duration
        self._faulted_id: str | None = None
        self._next_fault_at = now + self._rng.uniform(*fault_interval)

    @property
    def devices(self) -> dict[str, Device]:
        return dict(self._devices)

    def reconcile(self, entities: list[FleetEntity], now: float) -> tuple[list[str], list[str]]:
        wanted = {e.id: e for e in entities}
        removed = [
            did for did, dev in self._devices.items()
            if did not in wanted or wanted[did].kind != dev.kind
        ]
        for did in removed:
            del self._devices[did]
        added: list[str] = []
        for e in entities:
            home = (e.x, e.z)
            dev = self._devices.get(e.id)
            if dev is None:
                self._devices[e.id] = (
                    MachineDevice(e.id, home, self._rng) if e.kind == "machine" else RobotDevice(e.id, home, now)
                )
                added.append(e.id)
            elif isinstance(dev, MachineDevice):
                dev.home = home
            else:
                dev.set_home(home, now)
        return added, removed

    def _schedule_faults(self, now: float) -> None:
        if self._faulted_id is not None:
            dev = self._devices.get(self._faulted_id)
            if not isinstance(dev, MachineDevice) or not dev.is_faulted(now):
                self._faulted_id = None
                self._next_fault_at = now + self._rng.uniform(*self._fault_interval)
            return
        if now < self._next_fault_at:
            return
        machines = [d for d in self._devices.values() if isinstance(d, MachineDevice)]
        if not machines:
            self._next_fault_at = now + self._rng.uniform(*self._fault_interval)
            return
        target = self._rng.choice(machines)
        target.start_fault(now, self._fault_duration)
        self._faulted_id = target.id

    def tick(self, now: float, dt: float) -> list[tuple[str, str, MachineTelemetry | RobotTelemetry]]:
        self._schedule_faults(now)
        return [(dev.kind, did, dev.tick(now, dt)) for did, dev in self._devices.items()]

    def drain_events(self) -> list[tuple[str, str, object]]:
        out = []
        for did, dev in self._devices.items():
            if isinstance(dev, RobotDevice):
                out.extend(("robot", did, ev) for ev in dev.drain_events())
        return out

    def route_event(self, device_id: str, now: float) -> RouteChanged | None:
        dev = self._devices.get(device_id)
        return dev.route_event(now) if isinstance(dev, RobotDevice) else None
```

- [x] **Step 4: Run to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_fleet.py -v`
Expected: all PASS.

- [x] **Step 5: Commit**

```bash
git add apps/backend-sim/simulator/fleet.py apps/backend-sim/tests/test_fleet.py
git commit -m "feat(simulator): add Fleet with entity reconcile and fleet-wide fault scheduler"
```

---

### Task 8: Loopback transport, collector, factory, small helpers

**Files:**
- Create: `apps/backend-sim/telemetry/transport.py`, `telemetry/collector.py`, `telemetry/factory.py`, `telemetry/snapshot.py`, `telemetry/transitions.py`
- Test: `apps/backend-sim/tests/test_loopback_transport.py`, `tests/test_device_store_collector.py`, `tests/test_transitions.py`

- [x] **Step 1: Write the failing tests**

`tests/test_loopback_transport.py`:

```python
import pytest
from simulator.fleet import DEFAULT_ENTITIES
from telemetry.codec import FleetEntity
from telemetry.factory import build_transport
from telemetry.store import DeviceStateStore
from telemetry.transport import LoopbackTransport, Transport


@pytest.mark.asyncio
async def test_entities_and_ticks_flow_into_the_store():
    store = DeviceStateStore()
    t = LoopbackTransport(store, seed=1, clock=lambda: 1000.0)
    await t.publish_entities(DEFAULT_ENTITIES)
    t.step(now=1000.1, dt=0.1)
    assert set(store.machine_states()) == {"M1", "M2", "M3", "M4", "M5"}
    assert set(store.robots_snapshot()) == {"R1", "R2", "R3"}
    assert store.robot_path_detail("R2")["pathType"] == "idle_patrol"   # route event delivered


@pytest.mark.asyncio
async def test_removed_entities_disappear():
    store = DeviceStateStore()
    t = LoopbackTransport(store, seed=1, clock=lambda: 0.0)
    await t.publish_entities(DEFAULT_ENTITIES)
    await t.publish_entities([FleetEntity(id="R1", kind="robot", x=10, z=10)])
    t.step(now=0.1, dt=0.1)
    assert store.machine_states() == {} and set(store.robots_snapshot()) == {"R1"}


@pytest.mark.asyncio
async def test_start_stop_runs_and_cancels_background_task():
    store = DeviceStateStore()
    t = LoopbackTransport(store, seed=1, hz=100.0)
    await t.publish_entities(DEFAULT_ENTITIES)
    await t.start()
    import asyncio
    await asyncio.sleep(0.05)
    await t.stop()
    assert store.machine_states()


def test_health_and_protocol():
    t = LoopbackTransport(DeviceStateStore(), seed=1)
    assert isinstance(t, Transport)
    h = t.health()
    assert h["transport"] == "loopback" and h["broker"] == "n/a" and h["reconnects"] == 0


def test_factory_defaults_to_loopback_and_rejects_unknown():
    assert isinstance(build_transport({}, DeviceStateStore()), LoopbackTransport)
    with pytest.raises(ValueError):
        build_transport({"TELEMETRY_TRANSPORT": "carrier-pigeon"}, DeviceStateStore())
```

`tests/test_device_store_collector.py`:

```python
import pytest
from plugins.contracts import Collector
from telemetry.codec import MachineTelemetry
from telemetry.collector import DeviceStoreCollector
from telemetry.store import DeviceStateStore


@pytest.mark.asyncio
async def test_collects_machine_states_from_store_and_tracks_live_ids():
    store = DeviceStateStore()
    c = DeviceStoreCollector(store)
    assert isinstance(c, Collector)
    assert c.machine_ids == []
    store.set_known_devices({"M1": "machine", "R1": "robot"})
    assert c.machine_ids == ["M1"]
    store.on_telemetry("machine", "M1", MachineTelemetry(ts=1, seq=1, vibration=1, temperature=2, current=3, status="fault"))
    states = await c.collect()
    assert states["M1"].status == "fault"
```

`tests/test_transitions.py`:

```python
from telemetry.transitions import detect_fault_transitions


def test_detects_entering_and_leaving_fault():
    previous = {"M1": "normal", "M2": "fault", "M3": "fault"}
    current = {"M1": "fault", "M2": "normal", "M3": "fault", "M4": "fault"}
    entered, left = detect_fault_transitions(previous, current)
    assert sorted(entered) == ["M1", "M4"]
    assert left == ["M2"]


def test_fault_to_offline_counts_as_leaving():
    assert detect_fault_transitions({"M1": "fault"}, {"M1": "offline"}) == ([], ["M1"])
```

- [x] **Step 2: Run to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_loopback_transport.py tests/test_device_store_collector.py tests/test_transitions.py -v`
Expected: FAIL — modules not found.

- [x] **Step 3: Implement**

`telemetry/transport.py`:

```python
import asyncio
import time
from contextlib import suppress
from typing import Callable, Protocol, runtime_checkable

from simulator.fleet import Fleet
from telemetry.codec import FleetEntity
from telemetry.store import DeviceStateStore


@runtime_checkable
class Transport(Protocol):
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def publish_entities(self, entities: list[FleetEntity]) -> None: ...
    def health(self) -> dict: ...


class LoopbackTransport:
    """Runs the device Fleet inside the api process and feeds DeviceStateStore directly,
    through the same store API MqttTransport uses -- no broker needed (pytest, Railway,
    plain local runs)."""

    def __init__(self, store: DeviceStateStore, seed: int | None = None, hz: float = 10.0,
                 clock: Callable[[], float] = time.time):
        self._store = store
        self._clock = clock
        self._period = 1.0 / hz
        self._fleet = Fleet(seed=int(time.time()) if seed is None else seed, now=clock())
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def publish_entities(self, entities: list[FleetEntity]) -> None:
        self._store.set_known_devices({e.id: e.kind for e in entities})
        self._fleet.reconcile(entities, self._clock())

    def step(self, now: float, dt: float) -> None:
        for kind, device_id, telemetry in self._fleet.tick(now, dt):
            self._store.on_telemetry(kind, device_id, telemetry)
        for kind, device_id, event in self._fleet.drain_events():
            self._store.on_event(kind, device_id, event)

    async def _run(self) -> None:
        last = self._clock()
        while True:
            await asyncio.sleep(self._period)
            now = self._clock()
            self.step(now, now - last)
            last = now

    def health(self) -> dict:
        return {"transport": "loopback", "broker": "n/a", "reconnects": 0, **self._store.counts()}
```

`telemetry/collector.py`:

```python
from simulator.models import MachineState
from telemetry.store import DeviceStateStore


class DeviceStoreCollector:
    """Feeds DeviceStateStore into CollectorRegistry so PipelineStages and anomaly
    detection work unchanged. machine_ids is live: entity sync adds/removes machines."""

    def __init__(self, store: DeviceStateStore, id: str = "devices", poll_interval_sec: float = 0.1):
        self.id = id
        self.poll_interval_sec = poll_interval_sec
        self._store = store

    @property
    def machine_ids(self) -> list[str]:
        return self._store.machine_ids

    async def collect(self) -> dict[str, MachineState]:
        return self._store.machine_states()
```

`telemetry/factory.py`:

```python
from typing import Mapping

from telemetry.store import DeviceStateStore
from telemetry.transport import LoopbackTransport, Transport


def build_transport(env: Mapping[str, str], store: DeviceStateStore) -> Transport:
    kind = env.get("TELEMETRY_TRANSPORT", "loopback")
    if kind == "loopback":
        return LoopbackTransport(store)
    if kind == "mqtt":
        from telemetry.mqtt_transport import MqttTransport  # lazy: loopback never imports aiomqtt
        return MqttTransport(
            store,
            site=env.get("SDF_SITE", "local"),
            host=env.get("MQTT_HOST", "localhost"),
            port=int(env.get("MQTT_PORT", "1883")),
            keepalive=int(env.get("SDF_BRIDGE_KEEPALIVE", "15")),
        )
    raise ValueError(f"unknown TELEMETRY_TRANSPORT: {kind!r} (expected 'loopback' or 'mqtt')")
```

`telemetry/snapshot.py`:

```python
from simulator.models import SensorSnapshot


class LatestSnapshot:
    """The snapshot most recently broadcast to clients. Agents analyse exactly what the
    operator saw instead of drawing a fresh random sample."""

    def __init__(self) -> None:
        self._snapshot: SensorSnapshot | None = None

    def set(self, snapshot: SensorSnapshot) -> None:
        self._snapshot = snapshot

    def get(self) -> SensorSnapshot | None:
        return self._snapshot
```

`telemetry/transitions.py`:

```python
def detect_fault_transitions(previous: dict[str, str], current: dict[str, str]) -> tuple[list[str], list[str]]:
    """Return (entered_fault, left_fault) for machines present in `current`."""
    entered: list[str] = []
    left: list[str] = []
    for machine_id, status in current.items():
        before = previous.get(machine_id)
        if status == "fault" and before != "fault":
            entered.append(machine_id)
        elif before == "fault" and status != "fault":
            left.append(machine_id)
    return entered, left
```

- [x] **Step 4: Run to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_loopback_transport.py tests/test_device_store_collector.py tests/test_transitions.py -v`
Expected: all PASS. (`test_factory_defaults_to_loopback_and_rejects_unknown` does not import aiomqtt.)

- [x] **Step 5: Commit**

```bash
git add apps/backend-sim/telemetry apps/backend-sim/tests/test_loopback_transport.py apps/backend-sim/tests/test_device_store_collector.py apps/backend-sim/tests/test_transitions.py
git commit -m "feat(telemetry): add loopback transport, store collector, transport factory"
```

---

### Task 9: Gateway, DetailSimulator, installed plugins — switch off SensorSimulator

**Files:**
- Modify: `apps/backend-sim/gateway/ws_gateway.py`, `simulator/detail_simulator.py`, `plugins/installed.py`
- Modify tests: `tests/test_detail_simulator.py`, `tests/test_installed.py`
- Create test: `tests/test_ws_gateway.py`

- [ ] **Step 1: Write/adjust the failing tests**

`tests/test_ws_gateway.py`:

```python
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
```

Replace `tests/test_detail_simulator.py` with:

```python
from simulator.detail_simulator import DetailSimulator


def test_default_machines_present():
    sim = DetailSimulator(seed=42)
    assert all(sim.has_machine(m) for m in ["M1", "M2", "M3", "M4", "M5"])


def test_machine_detail_has_all_parts():
    sim = DetailSimulator(seed=42)
    detail = sim.get_machine_detail("M1")
    assert set(detail["components"].keys()) == {"body", "motor", "actuator", "sensor_unit"}


def test_machine_detail_wear_in_range():
    sim = DetailSimulator(seed=42)
    detail = sim.get_machine_detail("M2")
    for part, data in detail["components"].items():
        assert 0 <= data["wear"] <= 100


def test_thermal_grid_shape():
    sim = DetailSimulator(seed=42)
    detail = sim.get_machine_detail("M3")
    assert len(detail["thermalGrid"]) == 4
    assert all(len(row) == 4 for row in detail["thermalGrid"])


def test_inject_fault_raises_wear():
    sim = DetailSimulator(seed=42)
    sim.inject_component_fault("M1", "motor")
    detail = sim.get_machine_detail("M1")
    assert detail["components"]["motor"]["status"] in ("warn", "critical")


def test_sync_machines_adds_and_removes():
    sim = DetailSimulator(seed=42)
    sim.sync_machines(["M1", "M9"])
    assert sim.has_machine("M9") and not sim.has_machine("M2")
```

Replace `tests/test_installed.py` with:

```python
from plugins.installed import build_installed_collectors, installed_pipeline_stages
from telemetry.collector import DeviceStoreCollector
from telemetry.store import DeviceStateStore


def test_build_installed_collectors_registers_the_device_store_collector():
    store = DeviceStateStore()
    store.set_known_devices({"M1": "machine"})
    collectors = build_installed_collectors(store)
    assert [type(c) for c in collectors] == [DeviceStoreCollector]
    assert collectors[0].machine_ids == ["M1"]


def test_installed_pipeline_stages_starts_empty():
    assert installed_pipeline_stages == []
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_ws_gateway.py tests/test_detail_simulator.py tests/test_installed.py -v`
Expected: FAIL (gateway has no `apply_entities`; installed still takes a simulator).

- [ ] **Step 3: Update DetailSimulator**

In `simulator/detail_simulator.py`:
- Replace the import line `from simulator.sensor_simulator import MACHINE_POSITIONS, ROBOT_POSITIONS` with:

```python
from simulator.fleet import DEFAULT_ENTITIES

DEFAULT_MACHINE_IDS = [e.id for e in DEFAULT_ENTITIES if e.kind == "machine"]
```
- Replace `__init__` with:

```python
    def __init__(self, seed: int = 0, machine_ids: list[str] | None = None):
        self._rng = random.Random(seed)
        ids = DEFAULT_MACHINE_IDS if machine_ids is None else machine_ids
        self._base_wear: dict[str, dict[str, float]] = {
            mid: {p: self._rng.uniform(10, 70) for p in PARTS} for mid in ids
        }
        self._faulted_parts: dict[str, set[str]] = {mid: set() for mid in ids}
```
- Delete the methods `sync_robots`, `has_robot`, and `get_robot_path` (robot paths now come from `DeviceStateStore.robot_path_detail`).

- [ ] **Step 4: Update installed plugins**

Replace `plugins/installed.py` with:

```python
"""Static plugin registration -- the only file a plugin author needs to edit to
add a Collector or PipelineStage. dynamic_loader.py's importlib-based loader
calls CollectorRegistry.register()/PipelineRegistry.register() at the same
entry points used here, without changing this file's shape."""
from plugins.contracts import Collector, PipelineStage
from telemetry.collector import DeviceStoreCollector
from telemetry.store import DeviceStateStore


def build_installed_collectors(store: DeviceStateStore) -> list[Collector]:
    return [
        DeviceStoreCollector(store=store),
    ]


installed_pipeline_stages: list[PipelineStage] = []
```

- [ ] **Step 5: Update the gateway**

In `gateway/ws_gateway.py`:
- Add imports at top:

```python
from telemetry.codec import FleetEntity
from telemetry.topics import TopicError, validate_id
```
- Replace `__init__` with:

```python
    def __init__(self, transport=None, detail_sim=None):
        self._clients: set[WebSocket] = set()
        self._detail_subscriptions: dict[WebSocket, str] = {}
        self._transport = transport
        self._detail_sim = detail_sim
        # entity_id -> "machine" | "robot"
        self._entity_registry: dict[str, str] = {}
        self._entity_positions: dict[str, tuple[float, float]] = {}
```
- In `handle_client_message`, change the `sync_entities` branch to:

```python
        elif t == "sync_entities":
            await self._handle_sync_entities(msg.get("payload", {}))
```
- Replace `_handle_sync_entities` with:

```python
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
```

- [ ] **Step 6: Run to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_ws_gateway.py tests/test_detail_simulator.py tests/test_installed.py -v`
Expected: all PASS.

- [ ] **Step 7: Commit**

```bash
git add apps/backend-sim/gateway/ws_gateway.py apps/backend-sim/simulator/detail_simulator.py apps/backend-sim/plugins/installed.py apps/backend-sim/tests/test_ws_gateway.py apps/backend-sim/tests/test_detail_simulator.py apps/backend-sim/tests/test_installed.py
git commit -m "refactor(gateway): route entity sync through the telemetry transport"
```

---

### Task 10: Agents read the broadcast snapshot; main.py wiring; delete SensorSimulator

**Files:**
- Modify: `apps/backend-sim/agents/agent_b.py`, `agents/orchestrator.py`, `main.py`
- Delete: `simulator/sensor_simulator.py`, `plugins/simulator_collector.py`, `tests/test_simulator.py`, `tests/test_simulator_collector.py`
- Create test: `tests/test_orchestrator.py`, `tests/test_agent_b_prompt.py`

- [ ] **Step 1: Write the failing tests**

`tests/test_agent_b_prompt.py`:

```python
import pytest
from agents.agent_a import AnomalyReport
from agents.agent_b import run_agent_b


class FakeClient:
    def __init__(self):
        self.prompts: list[str] = []
        outer = self

        class Messages:
            async def create(self, **kwargs):
                outer.prompts.append(kwargs["messages"][0]["content"])

                class R:
                    content = [type("C", (), {"text": '{"robotId":"R2","path":[[1,1]],"eta_seconds":3}'})()]
                return R()

        self.messages = Messages()


def report():
    return AnomalyReport(severity="high", classification="bearing_fault",
                         affected_components=["motor"], confidence=0.9)


@pytest.mark.asyncio
async def test_prompt_uses_given_machine_position_and_skips_offline_robots():
    client = FakeClient()
    robots = {
        "R1": {"x": 1, "y": 1, "status": "offline"},
        "R2": {"x": 2, "y": 2, "status": "idle"},
    }
    plan = await run_agent_b("M42", (8.0, 9.0), report(), robots, client)
    assert plan.robotId == "R2"
    prompt = client.prompts[0]
    assert "M42 at position (8.0, 9.0)" in prompt
    assert '"R1"' not in prompt and '"R2"' in prompt
```

`tests/test_orchestrator.py`:

```python
import pytest
import agents.orchestrator as orch_mod
from agents.agent_a import AnomalyReport
from agents.agent_b import DispatchPlan
from agents.orchestrator import AgentOrchestrator
from gateway.event_bus import EventBus
from simulator.models import MachineState, RobotState, SensorSnapshot
from telemetry.snapshot import LatestSnapshot


class FakeGateway:
    def __init__(self, positions):
        self.sent: list[dict] = []
        self._positions = positions

    async def broadcast(self, msg):
        self.sent.append(msg)

    def get_entity_position(self, entity_id):
        return self._positions.get(entity_id)


def snapshot():
    return SensorSnapshot(
        ts=5,
        machines={"M1": MachineState(vibration=150, temperature=120, current=45, status="fault")},
        robots={"R1": RobotState(x=1, y=1, heading=0, status="offline"),
                "R2": RobotState(x=2, y=2, heading=0, status="idle")},
    )


@pytest.mark.asyncio
async def test_chain_errors_when_no_snapshot_yet():
    gw = FakeGateway({})
    o = AgentOrchestrator(EventBus(), gw, LatestSnapshot())
    await o._run_chain("M1")
    errors = [m for m in gw.sent if m["type"] == "agent_event" and m["payload"]["status"] == "error"]
    assert errors and errors[0]["payload"]["agentId"] == "A"


@pytest.mark.asyncio
async def test_chain_uses_broadcast_values_and_entity_position(monkeypatch):
    seen = {}

    async def fake_a(machine_id, history, client):
        seen["history"] = history
        return AnomalyReport(severity="high", classification="x", affected_components=[], confidence=0.9)

    async def fake_b(machine_id, machine_pos, report, robot_states, client):
        seen["pos"] = machine_pos
        seen["robots"] = robot_states
        return DispatchPlan(robotId="R2", path=[[2, 2]], eta_seconds=1.0)

    async def fake_c(machine_id, report, dispatch, client):
        return {"recommendation": "immediate_repair", "rationale": "", "fallback": False}

    monkeypatch.setattr(orch_mod, "run_agent_a", fake_a)
    monkeypatch.setattr(orch_mod, "run_agent_b", fake_b)
    monkeypatch.setattr(orch_mod, "run_agent_c", fake_c)

    latest = LatestSnapshot()
    latest.set(snapshot())
    gw = FakeGateway({"M1": (3.0, 4.0)})
    await AgentOrchestrator(EventBus(), gw, latest)._run_chain("M1")

    assert seen["history"] == [{"ts": 5, "vibration": 150, "temperature": 120, "current": 45}]
    assert seen["pos"] == (3.0, 4.0)
    assert seen["robots"]["R1"]["status"] == "offline"
    assert any(m["type"] == "robot_dispatch" for m in gw.sent)
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_b_prompt.py tests/test_orchestrator.py -v`
Expected: FAIL (signatures differ).

- [ ] **Step 3: Update agent B**

In `agents/agent_b.py`:
- Delete `from simulator.sensor_simulator import MACHINE_POSITIONS, ROBOT_POSITIONS`.
- Change the signature and the position lookup:

```python
async def run_agent_b(
    machine_id: str,
    machine_pos: tuple[float, float],
    report: AnomalyReport,
    robot_states: dict,
    client: AsyncAnthropic,
) -> DispatchPlan:
    idle_robots = [
```
(remove the old `machine_pos = MACHINE_POSITIONS[machine_id]` line; the prompt's `{machine_pos}` now formats the tuple, e.g. `(8.0, 9.0)`). The idle filter already excludes `"offline"` robots because it keeps only `status == "idle"`.

- [ ] **Step 4: Update the orchestrator**

In `agents/orchestrator.py`:
- Replace imports of `SensorSimulator` with `from telemetry.snapshot import LatestSnapshot`.
- Replace `__init__` with:

```python
    def __init__(self, bus: EventBus, gateway: WebSocketGateway, latest: LatestSnapshot, detail_sim=None):
        self._bus = bus
        self._gateway = gateway
        self._latest = latest
        self._detail_sim = detail_sim
        self._client = AsyncAnthropic(api_key=os.environ.get("ANTHROPIC_API_KEY", ""))
        self._running = False
```
- In `_run_chain`, replace from `snapshot = self._simulator.tick()` through the `history = [...]` statement with:

```python
        snapshot = self._latest.get()
        if snapshot is None or machine_id not in snapshot.machines:
            await self._emit("A", "error", "Machine no longer exists")
            return
        machine = snapshot.machines[machine_id]
        history = [
            {"ts": snapshot.ts, "vibration": machine.vibration,
             "temperature": machine.temperature, "current": machine.current}
        ]
```
- Replace the agent B call block (from `await self._emit("B", "running")` through `dispatch = await run_agent_b(...)`) with:

```python
        await self._emit("B", "running")
        machine_pos = self._gateway.get_entity_position(machine_id)
        if machine_pos is None:
            await self._emit("B", "error", "Machine position unknown")
            return
        robot_states = {rid: {"x": r.x, "y": r.y, "status": r.status}
                        for rid, r in snapshot.robots.items()}
        dispatch = await run_agent_b(machine_id, machine_pos, report, robot_states, self._client)
```

- [ ] **Step 5: Rewrite main.py wiring**

Replace `apps/backend-sim/main.py` with:

```python
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
import asyncio
import time
import os
from dotenv import load_dotenv
from gateway.event_bus import EventBus
from gateway.ws_gateway import WebSocketGateway
from simulator.detail_simulator import DetailSimulator
from simulator.fleet import DEFAULT_ENTITIES
from simulator.models import SensorSnapshot
from agents.orchestrator import AgentOrchestrator
from plugins.collector_registry import CollectorRegistry
from plugins.pipeline_registry import PipelineRegistry
from plugins.installed import build_installed_collectors, installed_pipeline_stages
from plugins.error_detection import detect_new_plugin_errors
from pathlib import Path
from plugins.dynamic_loader import dynamic_loader_loop
from telemetry.factory import build_transport
from telemetry.snapshot import LatestSnapshot
from telemetry.store import DeviceStateStore
from telemetry.transitions import detect_fault_transitions

load_dotenv()

# 워커가 (재)임포트될 때마다 갱신 — /health 의 started_at 이 안 바뀌면 stale 프로세스라는 신호
STARTED_AT = time.strftime("%Y-%m-%d %H:%M:%S")

bus = EventBus()
store = DeviceStateStore(stale_sec=float(os.environ.get("SDF_STALE_SEC", "1.0")))
transport = build_transport(os.environ, store)
detail_sim = DetailSimulator(seed=42)
latest_snapshot = LatestSnapshot()
gateway = WebSocketGateway(transport=transport, detail_sim=detail_sim)
orchestrator = AgentOrchestrator(bus, gateway, latest_snapshot, detail_sim)

collector_registry = CollectorRegistry()
pipeline_registry = PipelineRegistry()
for _collector in build_installed_collectors(store):
    collector_registry.register(_collector)
for _stage in installed_pipeline_stages:
    pipeline_registry.register(_stage)

UPLOADED_PLUGINS_DIR = Path(__file__).parent / "plugins" / "uploaded"

_last_status: dict[str, str] = {}
_last_collector_error_counts: dict[str, int] = {}
_last_pipeline_error_counts: dict[str, int] = {}

async def simulation_loop():
    """10Hz broadcast tick. Device state arrives through the telemetry transport into
    DeviceStateStore; DeviceStoreCollector feeds it through CollectorRegistry so plugin
    collectors and PipelineStages keep working. Faults are produced by the devices
    themselves -- this loop only reacts to status transitions."""
    while True:
        try:
            machines = {}
            for mid in store.machine_ids:
                cached = collector_registry.get_cached_state(mid)
                if cached is None:
                    continue  # not yet heard from (briefly, after an entity add)
                machines[mid] = pipeline_registry.run(mid, cached)

            snapshot = SensorSnapshot(
                ts=int(time.time() * 1000),
                machines=machines,
                robots=store.robots_snapshot(),
                srcTs=store.src_ts(),
            )
            latest_snapshot.set(snapshot)  # before anomaly events, so agents read this tick

            entered, left = detect_fault_transitions(
                _last_status, {mid: s.status for mid, s in machines.items()}
            )
            _last_status.update({mid: s.status for mid, s in machines.items()})
            for mid in entered:
                await bus.publish({"type": "anomaly_detected", "machineId": mid})
            for mid in left:
                detail_sim.clear_faults(mid)

            for event in detect_new_plugin_errors(
                collector_registry.get_all_errors(), "collector", _last_collector_error_counts
            ):
                await gateway.broadcast({"type": "plugin_error", "payload": event})
            for event in detect_new_plugin_errors(
                pipeline_registry.get_all_errors(), "pipeline_stage", _last_pipeline_error_counts
            ):
                await gateway.broadcast({"type": "plugin_error", "payload": event})

            msg = {"type": "sensor_update", "payload": snapshot.model_dump()}
            await gateway.broadcast(msg)          # direct — no bus middleman
            await bus.publish(msg)                # still notify orchestrator
        except Exception as e:
            print(f"[simulation_loop] error: {ascii(str(e))}", flush=True)
        await asyncio.sleep(0.1)

async def broadcast_loop():
    q = bus.subscribe()
    while True:
        try:
            await q.get()  # drain bus; sensor_update is already broadcast directly in simulation_loop
        except Exception as e:
            print(f"[broadcast_loop] error: {ascii(str(e))}", flush=True)

async def detail_loop():
    """Stream detail data at 2Hz to subscribed clients"""
    while True:
        subscribed = set(gateway._detail_subscriptions.values())
        for entity_id in subscribed:
            category = gateway.get_entity_category(entity_id)
            if category == "machine" and detail_sim.has_machine(entity_id):
                detail = detail_sim.get_machine_detail(entity_id)
                await gateway.broadcast_detail(entity_id, {
                    "type": "machine_detail",
                    "payload": detail,
                })
            elif category == "robot":
                path = store.robot_path_detail(entity_id)
                if path is not None:
                    await gateway.broadcast_detail(entity_id, {
                        "type": "robot_path",
                        "payload": path,
                    })
        await asyncio.sleep(0.5)

@asynccontextmanager
async def lifespan(app):
    # 시작 배너: 재시작이 실제로 새 코드로 떴는지 한눈에 확인 (pid/gateway id/시각)
    print(
        f"[startup] backend online - pid={os.getpid()} gateway_id={id(gateway)} started_at={STARTED_AT} "
        f"transport={transport.health()['transport']}",
        flush=True,
    )
    await gateway.apply_entities(DEFAULT_ENTITIES)  # devices run before any browser connects
    await transport.start()
    await collector_registry.prime_all()
    collector_registry.start_all()
    tasks = [
        asyncio.create_task(simulation_loop()),
        asyncio.create_task(broadcast_loop()),
        asyncio.create_task(orchestrator.start()),
        asyncio.create_task(detail_loop()),
        asyncio.create_task(dynamic_loader_loop(UPLOADED_PLUGINS_DIR, collector_registry, pipeline_registry)),
    ]
    yield
    collector_registry.stop_all()
    for t in tasks:
        t.cancel()
    await transport.stop()

app = FastAPI(title="SDF Digital Twin Backend", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "https://*.vercel.app"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/health")
async def health():
    # pid/gateway_id/started_at 으로 stale 프로세스 여부를 즉시 판별 가능
    return {
        "status": "ok",
        "clients": gateway.client_count,
        "pid": os.getpid(),
        "gateway_id": id(gateway),
        "started_at": STARTED_AT,
        "telemetry": transport.health(),
    }

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await gateway.connect(ws)
    try:
        while True:
            raw = await ws.receive_text()
            await gateway.handle_client_message(ws, raw)
    except WebSocketDisconnect:
        gateway.disconnect(ws)
```

- [ ] **Step 6: Delete the replaced modules and their tests**

```bash
cd apps/backend-sim && git rm simulator/sensor_simulator.py plugins/simulator_collector.py tests/test_simulator.py tests/test_simulator_collector.py
```
Then confirm nothing still references them:
Run: `grep -rn "sensor_simulator\|SensorSimulator\|SimulatorCollector\|simulator_collector" --include=*.py . | grep -v .venv`
Expected: no output.

- [ ] **Step 7: Run the whole backend suite**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: all PASS (mqtt-marked tests do not exist yet).

- [ ] **Step 8: Smoke-run the api in loopback mode**

Run (background): `cd apps/backend-sim && .venv/Scripts/python.exe -m uvicorn main:app --port 8000`
Then: `curl -s http://localhost:8000/health`
Expected JSON contains `"telemetry": {"transport": "loopback", "broker": "n/a", "reconnects": 0, "devices_online": 8, "devices_offline": 0}`. Stop the server afterwards (kill the PID listening on 8000).

- [ ] **Step 9: Commit**

```bash
git add -A apps/backend-sim
git commit -m "refactor(backend): drive the 10Hz loop from DeviceStateStore, drop SensorSimulator"
```

---

### Task 11: MQTT bridge (MqttTransport)

**Files:**
- Create: `apps/backend-sim/telemetry/mqtt_transport.py`
- Test: `apps/backend-sim/tests/test_mqtt_transport.py`

- [ ] **Step 1: Write the failing test**

```python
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
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_mqtt_transport.py -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement**

`telemetry/mqtt_transport.py`:

```python
import asyncio
import random
import time
from contextlib import suppress
from typing import Awaitable, Callable

import aiomqtt

from telemetry.codec import FleetEntities, FleetEntity, decode_event, decode_status, decode_telemetry, encode
from telemetry.reconnect import reconnect_forever
from telemetry.store import DeviceStateStore
from telemetry.topics import TopicError, bridge_subscriptions, entities_topic, parse_device_topic


def _as_bytes(payload) -> bytes:
    if payload is None:
        return b""
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    return str(payload).encode("utf-8")


class MqttTransport:
    """api-side bridge (spec section 4): subscribes to every device of the site and
    feeds DeviceStateStore; publishes the desired entity set (retained) for the
    simulator. Persistent session so QoS1 status/event survive short bridge drops."""

    def __init__(
        self,
        store: DeviceStateStore,
        *,
        site: str,
        host: str,
        port: int = 1883,
        keepalive: int = 15,
        client_factory: Callable[[], aiomqtt.Client] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rand: Callable[[], float] = random.random,
        clock: Callable[[], float] = time.time,
    ):
        self._store = store
        self._site = site
        self._client_factory = client_factory or (lambda: aiomqtt.Client(
            hostname=host, port=port, identifier=f"sdf-bridge-{site}",
            keepalive=keepalive, clean_session=False,
        ))
        self._sleep = sleep
        self._rand = rand
        self._clock = clock
        self._client: aiomqtt.Client | None = None
        self._entities: FleetEntities | None = None
        self._task: asyncio.Task | None = None
        self.broker_state = "reconnecting"
        self.reconnects = 0
        self.invalid_msgs = 0

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return  # idempotent: a second start() must not leak a second bridge task
        self._task = asyncio.create_task(reconnect_forever(
            self._session, label="mqtt-bridge", errors=(aiomqtt.MqttError, OSError),
            sleep=self._sleep, rand=self._rand, on_retry=self._on_retry,
        ))

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    def _on_retry(self) -> None:
        self.reconnects += 1

    async def _session(self, connected: Callable[[], None]) -> None:
        try:
            async with self._client_factory() as client:
                self._client = client
                self.broker_state = "connected"
                for topic in bridge_subscriptions(self._site):
                    await client.subscribe(topic, qos=1)
                connected()   # reset backoff only once subscriptions succeeded (a broker that
                              # accepts CONNECT but rejects SUBSCRIBE must not be hammered at 1s)
                print("[mqtt-bridge] connected", flush=True)
                if self._entities is not None:
                    await self._publish_entities(client)
                async for message in client.messages:
                    self.handle_message(str(message.topic), _as_bytes(message.payload))
        finally:
            self._client = None
            self.broker_state = "reconnecting"

    def handle_message(self, topic: str, payload: bytes) -> None:
        try:
            info = parse_device_topic(topic)
        except TopicError:
            self.invalid_msgs += 1
            return
        if info.site != self._site:
            return
        try:
            if info.channel == "telemetry":
                self._store.on_telemetry(info.kind, info.device_id, decode_telemetry(info.kind, payload))
            elif info.channel == "status":
                self._store.on_status(info.kind, info.device_id, decode_status(payload))
            elif info.channel == "event":
                self._store.on_event(info.kind, info.device_id, decode_event(payload))
        except ValueError:
            self.invalid_msgs += 1

    async def publish_entities(self, entities: list[FleetEntity]) -> None:
        self._store.set_known_devices({e.id: e.kind for e in entities})
        self._entities = FleetEntities(ts=int(self._clock() * 1000), entities=list(entities))
        client = self._client
        if client is None:
            return  # published by _session on the next connect
        try:
            await self._publish_entities(client)
        except aiomqtt.MqttError as e:
            # The session loop reconnects and republishes self._entities.
            print(f"[mqtt-bridge] entities publish failed, will retry on reconnect: {ascii(str(e))}", flush=True)

    async def _publish_entities(self, client) -> None:
        await client.publish(entities_topic(self._site), encode(self._entities), qos=1, retain=True)

    def health(self) -> dict:
        return {
            "transport": "mqtt",
            "broker": self.broker_state,
            "reconnects": self.reconnects,
            "invalid_msgs": self.invalid_msgs,
            "unknown_device_msgs": self._store.unknown_device_msgs,
            **self._store.counts(),
        }
```

- [ ] **Step 4: Run to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_mqtt_transport.py -v`
Expected: all PASS. If `aiomqtt.MqttError(...)` cannot be constructed with a single string argument in the installed version, raise it the way Task 1 Step 2 showed works and adjust the fake.

- [ ] **Step 5: Commit**

```bash
git add apps/backend-sim/telemetry/mqtt_transport.py apps/backend-sim/tests/test_mqtt_transport.py
git commit -m "feat(telemetry): add aiomqtt bridge with persistent session and backoff"
```

---

### Task 12: Simulator process (per-device links)

**Files:**
- Create: `apps/backend-sim/simulator/mqtt_runner.py`
- Test: `apps/backend-sim/tests/test_mqtt_runner.py`

- [ ] **Step 1: Write the failing test**

```python
import pytest
from simulator.fleet import DEFAULT_ENTITIES, Fleet
from simulator.mqtt_runner import SimulatorRunner
from telemetry.codec import ChaosCommand, FleetEntities, FleetEntity, encode


class FakeLink:
    def __init__(self, kind, device_id, on_connected):
        self.kind, self.device_id, self.on_connected = kind, device_id, on_connected
        self.is_up = False
        self.calls: list[str] = []
        self.published: list[tuple[str, object, int]] = []

    def start(self):
        self.calls.append("start")
        self.is_up = True

    async def stop(self, clear: bool = False):
        self.calls.append(f"stop(clear={clear})")
        self.is_up = False

    async def crash(self):
        self.calls.append("crash")
        self.is_up = False

    async def publish(self, channel, model, qos):
        self.published.append((channel, model, qos))
        return True


def make(chaos=True):
    links: dict[str, FakeLink] = {}

    def factory(kind, device_id, on_connected):
        link = FakeLink(kind, device_id, on_connected)
        links[device_id] = link
        return link

    runner = SimulatorRunner(site="local", fleet=Fleet(seed=1, now=0.0), link_factory=factory,
                             clock=lambda: 0.0, chaos_enabled=chaos)
    return runner, links


def entities(*ents):
    return encode(FleetEntities(ts=1, entities=list(ents)))


@pytest.mark.asyncio
async def test_entities_start_and_stop_links():
    runner, links = make()
    await runner.on_entities(encode(FleetEntities(ts=1, entities=DEFAULT_ENTITIES)))
    assert sorted(links) == ["M1", "M2", "M3", "M4", "M5", "R1", "R2", "R3"]
    assert all(l.calls == ["start"] for l in links.values())
    await runner.on_entities(entities(FleetEntity(id="R1", kind="robot", x=10, z=10)))
    assert links["M1"].calls == ["start", "stop(clear=True)"]
    assert links["R1"].calls == ["start"]


@pytest.mark.asyncio
async def test_bad_entities_payload_is_ignored():
    runner, links = make()
    await runner.on_entities(b"{nope")
    assert links == {}


@pytest.mark.asyncio
async def test_entities_with_unusable_ids_are_skipped():
    runner, links = make()
    await runner.on_entities(entities(FleetEntity(id="a/b", kind="robot", x=0, z=0),
                                      FleetEntity(id="R1", kind="robot", x=10, z=10)))
    assert sorted(links) == ["R1"]


@pytest.mark.asyncio
async def test_tick_publishes_telemetry_only_for_up_links_and_events_qos1():
    runner, links = make()
    await runner.on_entities(entities(FleetEntity(id="M1", kind="machine", x=0, z=0),
                                      FleetEntity(id="R1", kind="robot", x=10, z=10)))
    links["M1"].is_up = False
    await runner.tick_once(now=0.1, dt=0.1)
    assert links["M1"].published == []
    channels = [(c, q) for c, _, q in links["R1"].published]
    assert ("telemetry", 0) in channels and ("event", 1) in channels


@pytest.mark.asyncio
async def test_on_connected_republishes_robot_route():
    runner, links = make()
    await runner.on_entities(entities(FleetEntity(id="R1", kind="robot", x=10, z=10)))
    await runner.on_link_connected(links["R1"])
    channel, model, qos = links["R1"].published[-1]
    assert (channel, qos, model.type) == ("event", 1, "route_changed")


@pytest.mark.asyncio
async def test_chaos_crash_and_revive():
    runner, links = make(chaos=True)
    await runner.on_entities(entities(FleetEntity(id="R1", kind="robot", x=10, z=10)))
    await runner.on_chaos(encode(ChaosCommand(deviceId="R1", action="crash")))
    await runner.on_chaos(encode(ChaosCommand(deviceId="R1", action="revive")))
    await runner.on_chaos(encode(ChaosCommand(deviceId="nope", action="crash")))
    assert links["R1"].calls == ["start", "crash", "start"]


@pytest.mark.asyncio
async def test_chaos_ignored_when_disabled():
    runner, links = make(chaos=False)
    await runner.on_entities(entities(FleetEntity(id="R1", kind="robot", x=10, z=10)))
    await runner.on_chaos(encode(ChaosCommand(deviceId="R1", action="crash")))
    assert links["R1"].calls == ["start"]


@pytest.mark.asyncio
async def test_shutdown_stops_every_link_without_clearing():
    runner, links = make()
    await runner.on_entities(entities(FleetEntity(id="M1", kind="machine", x=0, z=0)))
    await runner.shutdown()
    assert links["M1"].calls == ["start", "stop(clear=False)"]
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_mqtt_runner.py -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement**

`simulator/mqtt_runner.py`:

```python
"""Simulator process: one MQTT connection (and one LWT) per simulated device.

Run: python -m simulator.mqtt_runner   (env: MQTT_HOST, MQTT_PORT, SDF_SITE,
SDF_DEVICE_KEEPALIVE, SIM_CHAOS_ENABLED)
"""
import asyncio
import os
import random
import signal
import sys
import time
from contextlib import suppress
from typing import Awaitable, Callable

import aiomqtt

from simulator.fleet import Fleet
from telemetry.codec import ChaosCommand, DeviceStatus, FleetEntities, decode, encode
from telemetry.reconnect import reconnect_forever
from telemetry.topics import TopicError, chaos_topic, device_topic, entities_topic, validate_id

MQTT_ERRORS = (aiomqtt.MqttError, OSError)


def _ms(now: float) -> int:
    return int(now * 1000)


class DeviceLink:
    """One MQTT connection per simulated device, carrying that device's own LWT."""

    def __init__(
        self,
        *,
        site: str,
        kind: str,
        device_id: str,
        on_connected: Callable[["DeviceLink"], Awaitable[None]],
        host: str = "localhost",
        port: int = 1883,
        keepalive: int = 5,
        client_factory: Callable[..., aiomqtt.Client] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rand: Callable[[], float] = random.random,
        clock: Callable[[], float] = time.time,
    ):
        self.site, self.kind, self.device_id = site, kind, device_id
        self._on_connected = on_connected
        self._client_factory = client_factory or (lambda identifier, will: aiomqtt.Client(
            hostname=host, port=port, identifier=identifier, keepalive=keepalive,
            will=will, clean_session=True,
        ))
        self._sleep, self._rand, self._clock = sleep, rand, clock
        self._status_topic = device_topic(site, kind, device_id, "status")
        self._client: aiomqtt.Client | None = None
        self._task: asyncio.Task | None = None
        self._down = True

    @property
    def is_up(self) -> bool:
        return self._client is not None

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._down = False
        self._task = asyncio.create_task(reconnect_forever(
            self._session, label=f"device {self.device_id}", errors=MQTT_ERRORS,
            sleep=self._sleep, rand=self._rand, should_stop=lambda: self._down,
        ))

    async def _session(self, connected: Callable[[], None]) -> None:
        will = aiomqtt.Will(
            self._status_topic,
            encode(DeviceStatus(state="offline", ts=_ms(self._clock()), reason="lwt")),
            qos=1, retain=True,
        )
        try:
            async with self._client_factory(f"sdf-{self.site}-{self.device_id}", will) as client:
                await client.publish(
                    self._status_topic,
                    encode(DeviceStatus(state="online", ts=_ms(self._clock()), reason="connect")),
                    qos=1, retain=True,
                )
                self._client = client
                connected()
                await self._on_connected(self)
                # Iterating messages is what surfaces a dropped connection (aiomqtt raises
                # MqttError here), so the reconnect loop notices. Machines subscribe to nothing;
                # robots gain a cmd subscription in Phase 10b.
                async for _message in client.messages:
                    pass
        finally:
            self._client = None

    async def publish(self, channel: str, model, qos: int) -> bool:
        client = self._client
        if client is None:
            return False
        try:
            await client.publish(device_topic(self.site, self.kind, self.device_id, channel), encode(model), qos=qos)
        except aiomqtt.MqttError:
            return False   # the session loop owns reconnecting; telemetry is QoS0 best effort
        return True

    async def stop(self, clear: bool = False) -> None:
        """Graceful: announce offline(shutdown) ourselves, optionally clear the retained
        status (device removed), then DISCONNECT -- so the broker does not fire the LWT."""
        self._down = True
        client = self._client
        if client is not None:
            try:
                await client.publish(
                    self._status_topic,
                    encode(DeviceStatus(state="offline", ts=_ms(self._clock()), reason="shutdown")),
                    qos=1, retain=True,
                )
                if clear:
                    await client.publish(self._status_topic, b"", qos=1, retain=True)
            except aiomqtt.MqttError as e:
                print(f"[device {ascii(self.device_id)}] shutdown publish failed (LWT covers it): {ascii(str(e))}", flush=True)
        await self._cancel()

    async def crash(self) -> None:
        """Drop the TCP connection without DISCONNECT so the broker publishes the LWT."""
        self._down = True
        client = self._client
        if client is not None:
            # aiomqtt has no public "drop without DISCONNECT"; close paho's socket directly.
            sock = client._client.socket()
            if sock is not None:
                sock.close()
        await self._cancel()

    async def _cancel(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError, *MQTT_ERRORS):
                await task


LinkFactory = Callable[[str, str, Callable[[DeviceLink], Awaitable[None]]], DeviceLink]


class SimulatorRunner:
    def __init__(self, *, site: str, fleet: Fleet, link_factory: LinkFactory,
                 clock: Callable[[], float] = time.time, hz: float = 10.0, chaos_enabled: bool = False):
        self._site = site
        self._fleet = fleet
        self._link_factory = link_factory
        self._clock = clock
        self._period = 1.0 / hz
        self._chaos_enabled = chaos_enabled
        self._links: dict[str, DeviceLink] = {}

    async def on_entities(self, payload: bytes) -> None:
        try:
            msg = decode(FleetEntities, payload)
        except ValueError as e:
            print(f"[simulator] ignoring bad entities payload: {ascii(str(e))[:200]}", flush=True)
            return
        valid = []
        for e in msg.entities:
            try:
                validate_id(e.id)   # a bad id would make DeviceLink's topic build raise and kill this task
            except TopicError:
                print(f"[simulator] skipping entity with unusable id {ascii(e.id)}", flush=True)
                continue
            valid.append(e)
        added, removed = self._fleet.reconcile(valid, self._clock())
        for device_id in removed:
            link = self._links.pop(device_id, None)
            if link is not None:
                await link.stop(clear=True)
        for device_id in added:
            device = self._fleet.devices[device_id]
            link = self._link_factory(device.kind, device_id, self.on_link_connected)
            self._links[device_id] = link
            link.start()
        print(f"[simulator] entities: +{ascii(added)} -{ascii(removed)}", flush=True)

    async def on_chaos(self, payload: bytes) -> None:
        if not self._chaos_enabled:
            print("[simulator] chaos command ignored (SIM_CHAOS_ENABLED is off)", flush=True)
            return
        try:
            cmd = decode(ChaosCommand, payload)
        except ValueError:
            return
        link = self._links.get(cmd.deviceId)
        if link is None:
            return
        print(f"[simulator] chaos {cmd.action} {ascii(cmd.deviceId)}", flush=True)
        if cmd.action == "crash":
            await link.crash()
        else:
            link.start()

    async def on_link_connected(self, link: DeviceLink) -> None:
        if link.kind == "robot":
            route = self._fleet.route_event(link.device_id, self._clock())
            if route is not None:
                await link.publish("event", route, qos=1)

    async def tick_once(self, now: float, dt: float) -> None:
        for _, device_id, telemetry in self._fleet.tick(now, dt):
            link = self._links.get(device_id)
            if link is not None and link.is_up:
                await link.publish("telemetry", telemetry, qos=0)
        for _, device_id, event in self._fleet.drain_events():
            link = self._links.get(device_id)
            if link is not None and link.is_up:
                await link.publish("event", event, qos=1)

    async def run_ticks(self) -> None:
        last = self._clock()
        while True:
            await asyncio.sleep(self._period)
            now = self._clock()
            await self.tick_once(now, now - last)
            last = now

    async def shutdown(self) -> None:
        for link in list(self._links.values()):
            await link.stop(clear=False)

    async def control_session(self, client_factory: Callable[[], aiomqtt.Client], connected: Callable[[], None]) -> None:
        async with client_factory() as client:
            await client.subscribe(entities_topic(self._site), qos=1)
            await client.subscribe(chaos_topic(self._site), qos=1)
            connected()
            print("[simulator] control connected", flush=True)
            async for message in client.messages:
                payload = message.payload if isinstance(message.payload, (bytes, bytearray)) else b""
                if str(message.topic) == entities_topic(self._site):
                    await self.on_entities(bytes(payload))
                else:
                    await self.on_chaos(bytes(payload))


async def main() -> None:
    site = os.environ.get("SDF_SITE", "local")
    host = os.environ.get("MQTT_HOST", "localhost")
    port = int(os.environ.get("MQTT_PORT", "1883"))
    keepalive = int(os.environ.get("SDF_DEVICE_KEEPALIVE", "5"))
    chaos = os.environ.get("SIM_CHAOS_ENABLED") == "1"

    def link_factory(kind, device_id, on_connected):
        return DeviceLink(site=site, kind=kind, device_id=device_id, on_connected=on_connected,
                          host=host, port=port, keepalive=keepalive)

    runner = SimulatorRunner(site=site, fleet=Fleet(seed=int(time.time()), now=time.time()),
                             link_factory=link_factory, chaos_enabled=chaos)

    def control_client():
        return aiomqtt.Client(hostname=host, port=port, identifier=f"sdf-sim-control-{site}", keepalive=15)

    print(f"[simulator] starting site={site} broker={host}:{port} keepalive={keepalive}s chaos={chaos}", flush=True)
    control = asyncio.create_task(reconnect_forever(
        lambda connected: runner.control_session(control_client, connected),
        label="simulator-control", errors=MQTT_ERRORS,
    ))
    ticks = asyncio.create_task(runner.run_ticks())
    stop = asyncio.Event()
    if sys.platform != "win32":
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
    try:
        await stop.wait()
    finally:
        control.cancel()
        ticks.cancel()
        await runner.shutdown()
        print("[simulator] stopped", flush=True)


if __name__ == "__main__":
    # aiomqtt needs add_reader(), which Windows' default Proactor loop lacks.
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)
```

- [ ] **Step 4: Run to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_mqtt_runner.py -v && .venv/Scripts/python.exe -m pytest -q`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add apps/backend-sim/simulator/mqtt_runner.py apps/backend-sim/tests/test_mqtt_runner.py
git commit -m "feat(simulator): add MQTT simulator process with per-device links and chaos"
```

---

### Task 13: Docker Compose stack + MQTT integration tests

**Files:**
- Create: `apps/backend-sim/Dockerfile`, `apps/backend-sim/.dockerignore`, `docker-compose.yml`, `deploy/mosquitto/mosquitto.conf`, `apps/backend-sim/tests/test_mqtt_integration.py`

- [ ] **Step 1: Write the integration tests (skipped locally)**

`tests/test_mqtt_integration.py`:

```python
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
from telemetry.codec import FleetEntity, MachineTelemetry, decode_status, encode  # noqa: E402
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


@pytest.mark.asyncio
async def test_crash_triggers_lwt_offline():
    s = site()
    seen = []
    async with aiomqtt.Client(HOST, identifier=f"watch-{s}") as watcher:
        await watcher.subscribe(device_topic(s, "robot", "R1", "status"), qos=1)
        task = asyncio.create_task(watch_statuses(watcher, seen))
        link = DeviceLink(site=s, kind="robot", device_id="R1", on_connected=noop, host=HOST, keepalive=5)
        link.start()
        assert await wait_for(lambda: any(st and st.state == "online" for _, st in seen))
        await link.crash()
        assert await wait_for(lambda: any(st and st.reason == "lwt" for _, st in seen), timeout=15)
        task.cancel()


@pytest.mark.asyncio
async def test_graceful_remove_publishes_shutdown_and_clears_retained():
    s = site()
    link = DeviceLink(site=s, kind="machine", device_id="M1", on_connected=noop, host=HOST)
    link.start()
    assert await wait_for(lambda: link.is_up)
    await link.stop(clear=True)
    seen = []
    async with aiomqtt.Client(HOST, identifier=f"late-{s}") as late:
        await late.subscribe(device_topic(s, "machine", "M1", "status"), qos=1)
        task = asyncio.create_task(watch_statuses(late, seen))
        await asyncio.sleep(1.0)
        task.cancel()
    assert seen == []   # nothing retained any more


@pytest.mark.asyncio
async def test_bridge_receives_telemetry_and_retains_entities():
    s = site()
    store = DeviceStateStore()
    bridge = MqttTransport(store, site=s, host=HOST)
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
    await bridge.stop()
```

- [ ] **Step 2: Confirm they skip locally**

Run: `.venv/Scripts/python.exe -m pytest tests/test_mqtt_integration.py -v`
Expected: 3 SKIPPED ("set SDF_MQTT_TEST_HOST").

- [ ] **Step 3: Container files**

`apps/backend-sim/Dockerfile`:

```dockerfile
FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.18 /uv /uvx /bin/
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
EXPOSE 8000
# Same image runs the simulator: command ["python", "-m", "simulator.mqtt_runner"]
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
```

`apps/backend-sim/.dockerignore`:

```
.venv
**/__pycache__
.pytest_cache
.env
```

`deploy/mosquitto/mosquitto.conf`:

```
# Local development only: anonymous access. In the cloud (Phase 11) the broker
# runs as a sidecar reachable only on the task's localhost -- see the Phase 11 spec.
listener 1883
allow_anonymous true
persistence true
persistence_location /mosquitto/data/
log_dest stdout
```

`docker-compose.yml` (repo root):

```yaml
services:
  mosquitto:
    image: eclipse-mosquitto:2
    container_name: sdf-mosquitto
    ports:
      - "127.0.0.1:1883:1883"   # host access for measurement scripts only
    volumes:
      - ./deploy/mosquitto/mosquitto.conf:/mosquitto/config/mosquitto.conf:ro
    healthcheck:
      test: ["CMD", "mosquitto_sub", "-t", "$$SYS/broker/version", "-C", "1", "-W", "3"]
      interval: 5s
      timeout: 5s
      retries: 10

  api:
    build: ./apps/backend-sim
    image: sdf-backend:local
    container_name: sdf-api
    env_file:
      - path: ./apps/backend-sim/.env
        required: false
    environment:
      TELEMETRY_TRANSPORT: mqtt
      MQTT_HOST: mosquitto
      SDF_SITE: local
    ports:
      - "8000:8000"
    depends_on:
      mosquitto:
        condition: service_healthy

  simulator:
    image: sdf-backend:local
    container_name: sdf-simulator
    command: ["python", "-m", "simulator.mqtt_runner"]
    environment:
      MQTT_HOST: mosquitto
      SDF_SITE: local
      SIM_CHAOS_ENABLED: "1"
      SDF_DEVICE_KEEPALIVE: ${SDF_DEVICE_KEEPALIVE:-5}
    depends_on:
      mosquitto:
        condition: service_healthy
      api:
        condition: service_started
```

- [ ] **Step 4: Build and start**

Run: `docker compose up -d --build`
Then: `docker compose ps` — expected: three services `running` (mosquitto `healthy`).
Then: `curl -s http://localhost:8000/health`
Expected: `"telemetry": {"transport": "mqtt", "broker": "connected", ... "devices_online": 8, "devices_offline": 0}` (allow ~5s after start). If `devices_online` stays 0, inspect `docker compose logs simulator api` before changing code.

- [ ] **Step 5: Run the integration tests inside compose**

Run: `docker compose run --rm -e SDF_MQTT_TEST_HOST=mosquitto api uv run --group dev pytest -m mqtt -v`
Expected: 3 PASS. If `test_crash_triggers_lwt_offline` fails, debug `DeviceLink.crash()` against the installed aiomqtt (Task 1 Step 2 output) — do not weaken the assertion.

- [ ] **Step 6: Broker-outage drill (manual, record observations for Task 16)**

```bash
docker compose stop mosquitto
sleep 3; curl -s http://localhost:8000/health    # expect broker "reconnecting", devices_offline 8
docker compose start mosquitto
sleep 10; curl -s http://localhost:8000/health   # expect broker "connected", devices_online 8
```

- [ ] **Step 7: Commit**

```bash
git add apps/backend-sim/Dockerfile apps/backend-sim/.dockerignore docker-compose.yml deploy/mosquitto/mosquitto.conf apps/backend-sim/tests/test_mqtt_integration.py
git commit -m "feat(phase10): add docker compose stack (mosquitto + api + simulator) and live-broker tests"
```

---

### Task 14: Frontend — types, robot motion, offline color

**Files:**
- Modify: `packages/types/src/index.ts`, `apps/host-twin/lib/threeHelpers.ts`, `apps/host-twin/hooks/useThreeScene.ts`, `apps/host-twin/hooks/useWebSocket.ts`, `apps/host-twin/app/page.tsx`
- Create: `apps/host-twin/lib/robotMotion.ts`
- Test: `apps/host-twin/__tests__/robotMotion.test.ts`, `apps/host-twin/__tests__/robotMaterial.test.ts`

- [ ] **Step 1: Write the failing tests**

`__tests__/robotMotion.test.ts`:

```ts
import { describe, it, expect } from "vitest"
import { nextRobotPosition, stepToward, FOLLOW_SPEED, ROBOT_SPEED, SNAP_DISTANCE } from "@/lib/robotMotion"

describe("stepToward", () => {
  it("moves at most maxStep and lands exactly on the target", () => {
    expect(stepToward({ x: 0, y: 0 }, { x: 3, y: 4 }, 1)).toEqual({ x: 0.6, y: 0.8 })
    expect(stepToward({ x: 0, y: 0 }, { x: 0.5, y: 0 }, 1)).toEqual({ x: 0.5, y: 0 })
  })
})

describe("nextRobotPosition — live (server owns the pose)", () => {
  it("follows the reported pose and ignores the client patrol", () => {
    const patrol = { waypoints: [[9, 9]] as [number, number][], index: 0 }
    const next = nextRobotPosition({ current: { x: 0, y: 0 }, delta: 1, demoMode: false, patrol, reported: { x: 1, y: 0 } })
    expect(next).toEqual({ x: 1, y: 0 })
    expect(patrol.index).toBe(0)
  })

  it("chases faster than the robot so it never falls permanently behind", () => {
    expect(FOLLOW_SPEED).toBeGreaterThan(ROBOT_SPEED)
    const next = nextRobotPosition({ current: { x: 0, y: 0 }, delta: 1, demoMode: false, reported: { x: 1.5, y: 0 } })
    expect(next.x).toBeCloseTo(FOLLOW_SPEED)
  })

  it("snaps when the reported pose jumps far (reconnect, relocation)", () => {
    const next = nextRobotPosition({ current: { x: 0, y: 0 }, delta: 0.016, demoMode: false, reported: { x: SNAP_DISTANCE, y: 0 } })
    expect(next).toEqual({ x: SNAP_DISTANCE, y: 0 })
  })

  it("holds still without a reported pose", () => {
    expect(nextRobotPosition({ current: { x: 2, y: 3 }, delta: 1, demoMode: false })).toEqual({ x: 2, y: 3 })
  })
})

describe("nextRobotPosition — demo (client patrol)", () => {
  it("walks the patrol and advances the index on arrival", () => {
    const patrol = { waypoints: [[0.5, 0], [0.5, 5]] as [number, number][], index: 0 }
    const next = nextRobotPosition({ current: { x: 0, y: 0 }, delta: 1, demoMode: true, patrol, reported: { x: 9, y: 9 } })
    expect(next).toEqual({ x: 0.5, y: 0 })
    expect(patrol.index).toBe(1)
  })

  it("wraps the patrol index", () => {
    const patrol = { waypoints: [[0, 0]] as [number, number][], index: 1 }
    nextRobotPosition({ current: { x: 0, y: 0 }, delta: 1, demoMode: true, patrol })
    expect(patrol.index).toBe(1)
  })
})
```

`__tests__/robotMaterial.test.ts`:

```ts
import { describe, it, expect } from "vitest"
import { getRobotMaterial, ROBOT_COLORS, STATUS_COLORS } from "@/lib/threeHelpers"

describe("robot / machine status colors", () => {
  it("renders offline robots gray and others green", () => {
    expect(getRobotMaterial("offline").color.getHex()).toBe(ROBOT_COLORS.offline)
    expect(getRobotMaterial("idle").color.getHex()).toBe(ROBOT_COLORS.online)
    expect(getRobotMaterial(undefined).color.getHex()).toBe(ROBOT_COLORS.online)
  })

  it("names offline explicitly for machines", () => {
    expect(STATUS_COLORS.offline).toBe(0x6b7280)
  })
})
```

- [ ] **Step 2: Run to verify they fail**

Run: `pnpm --filter @sdf/host-twin test -- robotMotion robotMaterial`
Expected: FAIL — `@/lib/robotMotion` not found / `getRobotMaterial` not exported.

- [ ] **Step 3: Implement robotMotion**

`apps/host-twin/lib/robotMotion.ts`:

```ts
export type Vec2 = { x: number; y: number }
export interface PatrolState { waypoints: [number, number][]; index: number }

/** Must match apps/backend-sim/simulator/devices.py ROBOT_SPEED. */
export const ROBOT_SPEED = 0.5
/** Live mode chases the reported pose faster than the robot moves, so rendering never lags permanently. */
export const FOLLOW_SPEED = ROBOT_SPEED * 2
/** A reported jump at least this far (reconnect, relocation) is snapped instead of animated. */
export const SNAP_DISTANCE = 2

export function stepToward(current: Vec2, target: Vec2, maxStep: number): Vec2 {
  const dx = target.x - current.x
  const dy = target.y - current.y
  const dist = Math.hypot(dx, dy)
  if (dist <= maxStep) return { x: target.x, y: target.y }
  return { x: current.x + (dx / dist) * maxStep, y: current.y + (dy / dist) * maxStep }
}

/** Client-side patrol, demo mode only. Advances patrol.index in place on arrival. */
function stepPatrol(current: Vec2, patrol: PatrolState, maxStep: number): Vec2 {
  if (patrol.index >= patrol.waypoints.length) patrol.index = 0
  const [tx, tz] = patrol.waypoints[patrol.index]
  const next = stepToward(current, { x: tx, y: tz }, maxStep)
  if (next.x === tx && next.y === tz) patrol.index++
  return next
}

export function nextRobotPosition(args: {
  current: Vec2
  delta: number
  demoMode: boolean
  patrol?: PatrolState
  reported?: Vec2
}): Vec2 {
  const { current, delta, demoMode, patrol, reported } = args
  if (demoMode) {
    const maxStep = ROBOT_SPEED * delta
    if (patrol && patrol.waypoints.length > 0) return stepPatrol(current, patrol, maxStep)
    return reported ? stepToward(current, reported, maxStep) : current
  }
  // Live: the backend device owns the pose; we only render what it reported.
  if (!reported) return current
  if (Math.hypot(reported.x - current.x, reported.y - current.y) >= SNAP_DISTANCE) {
    return { x: reported.x, y: reported.y }
  }
  return stepToward(current, reported, FOLLOW_SPEED * delta)
}
```

- [ ] **Step 4: Robot material + offline machine color**

In `apps/host-twin/lib/threeHelpers.ts`, change `STATUS_COLORS` to:

```ts
export const STATUS_COLORS: Record<string, number> = {
  normal: 0x3b82f6,
  degraded: 0xf59e0b,
  fault: 0xef4444,
  offline: 0x6b7280,
}
```
and replace `buildRobotMesh` with:

```ts
export const ROBOT_COLORS = { online: 0x10b981, offline: 0x6b7280 } as const

export function getRobotMaterial(status?: string): THREE.MeshStandardMaterial {
  const offline = status === "offline"
  return getMat(offline ? "robot_offline" : "robot", () =>
    new THREE.MeshStandardMaterial({ color: offline ? ROBOT_COLORS.offline : ROBOT_COLORS.online })
  ) as THREE.MeshStandardMaterial
}

export function buildRobotMesh(poolId: string): THREE.Mesh {
  const geo = getGeo("robot", () => new THREE.CylinderGeometry(0.3, 0.3, 0.4, 8))
  const mesh = new THREE.Mesh(geo, getRobotMaterial())
  mesh.userData.entityId = poolId
  mesh.userData.entityType = "robot"
  return mesh
}
```

- [ ] **Step 5: Run the unit tests**

Run: `pnpm --filter @sdf/host-twin test -- robotMotion robotMaterial`
Expected: all PASS.

- [ ] **Step 6: Use it in the scene**

In `apps/host-twin/hooks/useThreeScene.ts`:
- Add `getRobotMaterial` to the `@/lib/threeHelpers` import list, and add `import { nextRobotPosition } from "@/lib/robotMotion"`.
- Delete the line `const ROBOT_SPEED = 0.5 // units per second — 1 grid per 2 seconds`.
- Change the comment above `DEFAULT_PATROLS` to `// Client-side patrol circuits — demo mode only; live robots follow the backend's reported pose`.
- Replace the whole block starting at `const wp = robotWaypointsRef.current[entity.id]` and ending at the closing brace of the `else { // No path yet — move toward sensor-reported position ... }` branch (the code shown in the spec review at lines ~332-367) with:

```ts
            const next = nextRobotPosition({
              current: { x: mesh.position.x, y: mesh.position.z },
              delta,
              demoMode: store.demoMode,
              patrol: robotWaypointsRef.current[entity.id],
              reported: robotPosRef.current[entity.id],
            })
            mesh.position.x = next.x
            mesh.position.z = next.y

            const robotStatus = store.robots[entity.id]?.status
            if (mesh.userData.status !== robotStatus) {
              mesh.material = getRobotMaterial(robotStatus)
              mesh.userData.status = robotStatus
            }
```
- Change the comment `// Start patrolling immediately; backend robot_path will override when selected` to `// Demo-mode patrol circuit (live mode ignores it)`.
- Delete the `updateRobotPath` function and remove `updateRobotPath` from the hook's return object.

In `apps/host-twin/hooks/useWebSocket.ts`:
- Remove the `updateRobotPath?: ...` parameter (last parameter).
- In the `robot_path` branch delete `updateRobotPath?.(msg.payload.robotId, msg.payload.recommendedPath)` (keep `store.setRobotPath` and `updatePathLine`).

In `apps/host-twin/app/page.tsx`:
- Remove `updateRobotPath` from the `useThreeScene` destructuring and from the `useWebSocket(...)` argument list.

- [ ] **Step 7: Types**

In `packages/types/src/index.ts`:

```ts
export type RobotStatus = "idle" | "moving" | "dispatched" | "arrived" | "offline"
```
and in `SensorSnapshot` add after `robots`:

```ts
  /** device id -> last telemetry publish time (unix ms). Added in Phase 10 for latency measurement; optional. */
  srcTs?: Record<string, number>
```

- [ ] **Step 8: Verify the frontend**

Run: `pnpm --filter @sdf/host-twin typecheck && pnpm --filter @sdf/host-twin test && pnpm --filter @sdf/host-twin lint && pnpm --filter @sdf/types typecheck`
Expected: all pass. `grep -rn "updateRobotPath" apps/host-twin --include=*.ts --include=*.tsx | grep -v node_modules` → no output.

- [ ] **Step 9: Visual check against the compose stack**

With `docker compose up -d` running, start `pnpm --filter @sdf/host-twin dev`, open `http://localhost:3000` (use the `run` skill or Claude in Chrome). Confirm: robots move along their patrols; `docker compose kill simulator` turns all robots gray and frozen within a few seconds and machines gray; `docker compose start simulator` restores motion. Toggle demo mode: robots patrol client-side.

- [ ] **Step 10: Commit**

```bash
git add packages/types/src/index.ts apps/host-twin/lib apps/host-twin/hooks apps/host-twin/app/page.tsx apps/host-twin/__tests__/robotMotion.test.ts apps/host-twin/__tests__/robotMaterial.test.ts
git commit -m "feat(host-twin): render backend-reported robot poses, gray out offline robots"
```

---

### Task 15: Measurement scripts

**Files:**
- Create: `apps/backend-sim/scripts/__init__.py`, `scripts/measure/__init__.py` (both empty), `scripts/measure/stats.py`, `scripts/measure/e2e_latency.py`, `scripts/measure/disconnect_latency.py`
- Test: `apps/backend-sim/tests/test_measure_stats.py`

- [ ] **Step 1: Write the failing test**

```python
import pytest
from scripts.measure.stats import percentile, summarize


def test_nearest_rank_percentile_returns_observed_samples():
    values = [5.0, 1.0, 3.0, 2.0, 4.0]
    assert percentile(values, 50) == 3.0
    assert percentile(values, 95) == 5.0
    assert percentile(values, 0) == 1.0


def test_percentile_of_nothing_is_an_error():
    with pytest.raises(ValueError):
        percentile([], 50)


def test_summarize():
    assert summarize([1.0, 2.0, 3.0, 4.0]) == {"n": 4, "min": 1.0, "p50": 2.0, "p95": 4.0, "max": 4.0}
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_measure_stats.py -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement stats**

`scripts/measure/stats.py`:

```python
import math


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile: always returns an observed sample (no interpolation)."""
    if not values:
        raise ValueError("no samples")
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def summarize(values: list[float]) -> dict:
    return {
        "n": len(values),
        "min": min(values),
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "max": max(values),
    }
```

- [ ] **Step 4: Run to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_measure_stats.py -v`
Expected: PASS.

- [ ] **Step 5: e2e latency script**

`scripts/measure/e2e_latency.py`:

```python
"""Measurement (a): device publish -> WebSocket receive latency (spec section 9).

Usage (repo root, stack running):
  apps/backend-sim/.venv/Scripts/python.exe apps/backend-sim/scripts/measure/e2e_latency.py \
      --label mqtt --duration 60 --runs 3 --out docs/measurements/raw/phase10-e2e-mqtt.csv
"""
import argparse
import asyncio
import csv
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import websockets  # noqa: E402
from scripts.measure.stats import summarize  # noqa: E402


async def collect(url: str, duration: float) -> list[tuple[str, int, float, float]]:
    samples: list[tuple[str, int, float, float]] = []
    last: dict[str, int] = {}
    async with websockets.connect(url, max_size=None) as ws:
        end = time.time() + duration
        while time.time() < end:
            raw = await asyncio.wait_for(ws.recv(), timeout=5)
            recv_ms = time.time() * 1000
            msg = json.loads(raw)
            if msg.get("type") != "sensor_update":
                continue
            for device_id, src in msg["payload"].get("srcTs", {}).items():
                if last.get(device_id) == src:
                    continue   # same device sample re-broadcast by the 10Hz loop; count once
                last[device_id] = src
                samples.append((device_id, src, recv_ms, recv_ms - src))
    return samples


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="ws://localhost:8000/ws")
    ap.add_argument("--duration", type=float, default=60)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--label", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    all_latencies: list[float] = []
    with out.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["label", "run", "device", "src_ts_ms", "recv_ms", "latency_ms"])
        for run in range(1, args.runs + 1):
            samples = await collect(args.url, args.duration)
            for device_id, src, recv_ms, lat in samples:
                w.writerow([args.label, run, device_id, src, f"{recv_ms:.1f}", f"{lat:.1f}"])
            lats = [s[3] for s in samples]
            all_latencies.extend(lats)
            print(f"run {run}: {summarize(lats)}", flush=True)
    print(f"ALL ({args.label}): {summarize(all_latencies)}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
```

- [ ] **Step 6: Disconnect latency script**

`scripts/measure/disconnect_latency.py`:

```python
"""Measurement (b): device disconnect -> offline on WS (t_ui) and LWT on MQTT (t_lwt).

Scenarios (spec section 9):
  crash  - chaos topic closes R1's socket without DISCONNECT
  kill   - docker kill sdf-simulator (SIGKILL)
  pause  - docker pause sdf-simulator (process frozen, sockets stay open)

Usage (repo root, stack running, SIM_CHAOS_ENABLED=1 for crash):
  apps/backend-sim/.venv/Scripts/python.exe apps/backend-sim/scripts/measure/disconnect_latency.py \
      --scenario crash --trials 10 --keepalive 5 --out docs/measurements/raw/phase10-disconnect.csv
"""
import argparse
import asyncio
import csv
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import aiomqtt  # noqa: E402
import websockets  # noqa: E402
from scripts.measure.stats import summarize  # noqa: E402
from telemetry.codec import ChaosCommand, decode_status, encode  # noqa: E402
from telemetry.topics import chaos_topic, parse_device_topic  # noqa: E402

SIM_CONTAINER = "sdf-simulator"


def docker(*args: str) -> None:
    subprocess.run(["docker", *args], check=True, capture_output=True)


class Watch:
    """Latest WS snapshot statuses + first live (non-retained) LWT per device."""

    def __init__(self):
        self.statuses: dict[str, str] = {}
        self.lwt_at: dict[str, float] = {}
        self.ui_offline_at: dict[str, float] = {}

    def reset(self):
        self.lwt_at.clear()
        self.ui_offline_at.clear()

    async def ws(self, url: str):
        async with websockets.connect(url, max_size=None) as ws:
            async for raw in ws:
                now = time.time()
                msg = json.loads(raw)
                if msg.get("type") != "sensor_update":
                    continue
                p = msg["payload"]
                current = {**{k: v["status"] for k, v in p["machines"].items()},
                           **{k: v["status"] for k, v in p["robots"].items()}}
                for device_id, status in current.items():
                    if status == "offline" and device_id not in self.ui_offline_at:
                        self.ui_offline_at[device_id] = now
                self.statuses = current

    async def mqtt(self, host: str, site: str):
        async with aiomqtt.Client(host, identifier=f"measure-{time.time_ns()}") as c:
            await c.subscribe(f"sdf/{site}/+/+/status", qos=1)
            async for m in c.messages:
                if m.retain:
                    continue   # replayed state from before this trial
                st = decode_status(bytes(m.payload) if m.payload else b"")
                if st and st.reason == "lwt":
                    device_id = parse_device_topic(str(m.topic)).device_id
                    self.lwt_at.setdefault(device_id, time.time())


def elapsed_ms(times: dict[str, float], targets: list[str], t0: float) -> float | None:
    """Time until the LAST target was observed; None if any target never was."""
    if not all(d in times for d in targets):
        return None
    return round((max(times[d] for d in targets) - t0) * 1000, 1)


async def wait_until(pred, timeout: float) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        await asyncio.sleep(0.02)
    return False


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", choices=["crash", "kill", "pause"], required=True)
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--keepalive", type=int, required=True, help="SDF_DEVICE_KEEPALIVE the simulator runs with (recorded only)")
    ap.add_argument("--device", default="R1")
    ap.add_argument("--url", default="ws://localhost:8000/ws")
    ap.add_argument("--mqtt-host", default="localhost")
    ap.add_argument("--site", default="local")
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    watch = Watch()
    tasks = [asyncio.create_task(watch.ws(args.url)), asyncio.create_task(watch.mqtt(args.mqtt_host, args.site))]
    assert await wait_until(lambda: watch.statuses and all(s != "offline" for s in watch.statuses.values()), 30), \
        "stack not healthy: some devices offline before the first trial"
    devices = sorted(watch.statuses)
    targets = [args.device] if args.scenario == "crash" else devices

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    new_file = not out.exists()
    rows: list[tuple[float | None, float | None]] = []
    async with aiomqtt.Client(args.mqtt_host, identifier=f"measure-ctl-{time.time_ns()}") as ctl:
        with out.open("a", newline="") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(["scenario", "keepalive_s", "trial", "targets", "t_ui_ms", "t_lwt_ms"])
            for trial in range(1, args.trials + 1):
                await asyncio.sleep(2)
                watch.reset()
                t0 = time.time()
                if args.scenario == "crash":
                    await ctl.publish(chaos_topic(args.site), encode(ChaosCommand(deviceId=args.device, action="crash")), qos=1)
                elif args.scenario == "kill":
                    docker("kill", SIM_CONTAINER)
                else:
                    docker("pause", SIM_CONTAINER)
                await wait_until(lambda: all(d in watch.ui_offline_at and d in watch.lwt_at for d in targets), args.timeout)
                ui_ms = elapsed_ms(watch.ui_offline_at, targets, t0)    # None = not observed within timeout
                lwt_ms = elapsed_ms(watch.lwt_at, targets, t0)
                w.writerow([args.scenario, args.keepalive, trial, len(targets), ui_ms, lwt_ms])
                f.flush()
                rows.append((ui_ms, lwt_ms))
                print(f"trial {trial}: t_ui={ui_ms}ms t_lwt={lwt_ms}ms", flush=True)
                # recover
                if args.scenario == "crash":
                    await ctl.publish(chaos_topic(args.site), encode(ChaosCommand(deviceId=args.device, action="revive")), qos=1)
                elif args.scenario == "kill":
                    docker("start", SIM_CONTAINER)
                else:
                    docker("unpause", SIM_CONTAINER)
                ok = await wait_until(lambda: all(watch.statuses.get(d) not in (None, "offline") for d in devices), 60)
                if not ok:
                    print("recovery timed out; stopping", flush=True)
                    break
    for t in tasks:
        t.cancel()
    ui = [r[0] for r in rows if r[0] is not None]
    lwt = [r[1] for r in rows if r[1] is not None]
    print(f"{args.scenario} keepalive={args.keepalive}s  t_ui: {summarize(ui) if ui else 'not observed'}", flush=True)
    print(f"{args.scenario} keepalive={args.keepalive}s  t_lwt: {summarize(lwt) if lwt else 'not observed'}", flush=True)


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)
```

- [ ] **Step 7: Suite + commit**

Run: `.venv/Scripts/python.exe -m pytest -q` → all PASS.

```bash
git add apps/backend-sim/scripts apps/backend-sim/tests/test_measure_stats.py
git commit -m "feat(measure): add e2e latency and disconnect latency measurement scripts"
```

---

### Task 16: Run the measurements and record them

**Files:**
- Create: `docs/measurements/phase10.md`, `docs/measurements/raw/*.csv`

Rules: copy numbers only from script output. Anything not run is written as `미측정` with the reason. Use the condition block below verbatim with real values filled in from the commands shown.

- [ ] **Step 1: Capture conditions**

```bash
git rev-parse --short HEAD; docker --version; docker compose version
docker exec sdf-mosquitto mosquitto -h | head -1
powershell -NoProfile -Command "(Get-CimInstance Win32_Processor).Name; (Get-CimInstance Win32_OperatingSystem).Caption"
```

- [ ] **Step 2: (a) MQTT path**

```bash
docker compose up -d --build
apps/backend-sim/.venv/Scripts/python.exe apps/backend-sim/scripts/measure/e2e_latency.py --label mqtt --duration 60 --runs 3 --out docs/measurements/raw/phase10-e2e-mqtt.csv
```

- [ ] **Step 3: (a) loopback baseline**

```bash
docker compose stop api simulator
cd apps/backend-sim && TELEMETRY_TRANSPORT=loopback .venv/Scripts/python.exe -m uvicorn main:app --port 8000 &
cd ../.. && apps/backend-sim/.venv/Scripts/python.exe apps/backend-sim/scripts/measure/e2e_latency.py --label loopback --duration 60 --runs 3 --out docs/measurements/raw/phase10-e2e-loopback.csv
```
Stop the local uvicorn afterwards (kill the PID on port 8000), then `docker compose start api simulator`.

- [ ] **Step 4: (b) crash, kill, pause at keepalive 5**

```bash
M=apps/backend-sim/scripts/measure/disconnect_latency.py; P=apps/backend-sim/.venv/Scripts/python.exe; O=docs/measurements/raw/phase10-disconnect.csv
$P $M --scenario crash --trials 10 --keepalive 5 --out $O
$P $M --scenario kill  --trials 3  --keepalive 5 --out $O
$P $M --scenario pause --trials 3  --keepalive 5 --out $O
```

- [ ] **Step 5: (b) pause at keepalive 2**

```bash
SDF_DEVICE_KEEPALIVE=2 docker compose up -d simulator
$P $M --scenario pause --trials 3 --keepalive 2 --out $O
docker compose up -d simulator    # back to the default keepalive
```

- [ ] **Step 6: Write `docs/measurements/phase10.md`**

Structure (fill every `<...>` from Steps 1–5 output; never estimate):

```markdown
# Phase 10 측정 결과

## 조건
- 커밋: <hash> / 측정일: <YYYY-MM-DD>
- 호스트: <OS>, <CPU>, Docker <version>, Compose <version>, Mosquitto <version>
- 구성: docker compose (mosquitto + api + simulator), 장치 8 (기계 5, 로봇 3), 같은 호스트에서 측정
- 설정: SDF_STALE_SEC=1.0, SDF_DEVICE_KEEPALIVE=<5|2>, SDF_BRIDGE_KEEPALIVE=15, api 루프 10Hz

## (a) 발행 → WS 수신 지연
| 경로 | 샘플 수 | p50 (ms) | p95 (ms) | max (ms) |
|---|---|---|---|---|
| MQTT (simulator → mosquitto → bridge → WS) | <n> | <p50> | <p95> | <max> |
| loopback (같은 프로세스) | <n> | <p50> | <p95> | <max> |

측정 지점과 한계: WS 클라이언트(Python, 같은 호스트)에서 측정 — 브라우저 렌더링은 포함하지 않음. api 10Hz 루프의 샘플링 대기(0~100ms)가 두 경로 모두에 포함되며, 이는 WS 10Hz 제한에 따른 설계상 지연. 원시값: `raw/phase10-e2e-*.csv`.

## (b) 단절 → offline 표시
| 시나리오 | keepalive | 시행 | t_ui p50 / max (ms) | t_lwt p50 / max (ms) |
|---|---|---|---|---|
| crash (R1 소켓 close) | 5s | <n> | <..> | <..> |
| kill (SIGKILL, 전 장치) | 5s | <n> | <..> | <..> |
| pause (hang, 전 장치) | 5s | <n> | <..> | <..> |
| pause (hang, 전 장치) | 2s | <n> | <..> | <..> |

해석: <observed relationship between t_ui and t_lwt per scenario, citing only the numbers above>. 원시값: `raw/phase10-disconnect.csv`.

## 브로커 장애 드릴 (Task 13 Step 6)
<what /health reported during and after the outage; durations only if measured>
```

- [ ] **Step 7: Commit**

```bash
git add docs/measurements
git commit -m "docs(measurements): record Phase 10 latency and disconnect measurements"
```

---

### Task 17: Architecture and run docs

**Files:**
- Modify: `docs/ARCHITECTURE.md`, `HOW_TO_RUN.md`

- [ ] **Step 1: ARCHITECTURE.md**
  - Replace the backend box that says `CollectorRegistry (polls SensorSimulator @10Hz)` and the `SensorSimulator` references with: transport (`loopback`|`mqtt`) → `DeviceStateStore` → `DeviceStoreCollector` → `CollectorRegistry` → `PipelineRegistry` → `simulation_loop`.
  - Rewrite §2.3 (currently "SensorSimulator") as "Devices and telemetry transport": `simulator/devices.py`, `simulator/fleet.py` (fault scheduler rule), `simulator/mqtt_runner.py`, topic table (copy spec §5 table), offline rules (spec §6.1), and the note that robot motion is now backend-owned.
  - Update the file tree (`sensor_simulator.py`, `simulator_collector.py` removed; `telemetry/` added).
  - Link the spec and `docs/measurements/phase10.md`. No numbers other than those in `phase10.md`.

- [ ] **Step 2: HOW_TO_RUN.md**
  - Add a "MQTT mode (docker compose)" section: `docker compose up -d --build`, frontend `pnpm --filter @sdf/host-twin dev`, `/health` telemetry block, chaos command example (`mosquitto_pub` inside the container: `docker exec sdf-mosquitto mosquitto_pub -t sdf/local/sim/chaos -m '{"deviceId":"R1","action":"crash"}'`), how to run `pytest -m mqtt` in compose.
  - State that the default (`TELEMETRY_TRANSPORT` unset) is loopback and needs no broker.
  - Replace references to `SimulatorCollector` / `plugins/simulator_collector.py` with `DeviceStoreCollector` / `telemetry/collector.py`, and to machine ownership "M1–M5 owned by SimulatorCollector" with "owned by DeviceStoreCollector (collector id `devices`)".
  - Windows note from Task 1 Step 3.

- [ ] **Step 3: Commit**

```bash
git add docs/ARCHITECTURE.md HOW_TO_RUN.md
git commit -m "docs(phase10): document MQTT telemetry pipeline and compose workflow"
```

---

### Task 18: Final verification

- [ ] **Step 1:** `cd apps/backend-sim && .venv/Scripts/python.exe -m pytest -q` → all pass (mqtt tests skipped).
- [ ] **Step 2:** `docker compose run --rm -e SDF_MQTT_TEST_HOST=mosquitto api uv run --group dev pytest -m mqtt -v` → 3 pass.
- [ ] **Step 3:** `pnpm --filter @sdf/host-twin typecheck && pnpm --filter @sdf/host-twin test && pnpm --filter @sdf/host-twin lint && pnpm --filter @sdf/plugin-runtime test` → pass.
- [ ] **Step 4:** Walk spec §13 10a acceptance checklist; for each item note the evidence (command output / observation). Any unmet item becomes a fix task before 10b starts.
- [ ] **Step 5:** `git status` clean; push the branch: `git push -u origin feat/phase10-mqtt`.
