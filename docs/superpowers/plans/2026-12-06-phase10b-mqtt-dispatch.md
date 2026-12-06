# Phase 10b — Dispatch over MQTT Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The agent chain's dispatch decision travels to the chosen robot as an MQTT command (QoS 1); the simulated robot accepts it, drives the path, reports `arrived`, then resumes patrol — and offline robots are never chosen.

**Architecture:** Builds on Phase 10a (must be complete: `docs/superpowers/plans/2026-12-06-phase10a-mqtt-telemetry.md`). `RobotDevice` gains a mission state machine; `Fleet.dispatch` resolves the target machine; both transports gain `send_dispatch` (loopback → Fleet directly, MQTT → `sdf/{site}/robot/{id}/cmd`). The simulator's robot links subscribe to their own `cmd` topic. Agent B falls back to the nearest online robot instead of a hard-coded `R1`.

**Tech Stack:** same as 10a.

**Spec:** `docs/superpowers/specs/2026-12-06-phase10-mqtt-telemetry-design.md` §5 (cmd topic, session policy), §7 (10b), §11 (QoS 1 + idempotent missionId), §13 (10b acceptance).

**Conventions:** identical to 10a (backend commands from `apps/backend-sim` with `.venv/Scripts/python.exe -m pytest`, ASCII-only prints, no unmeasured numbers, commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`).

---

## File map

| File | Change |
|---|---|
| `apps/backend-sim/simulator/devices.py` | `RobotDevice.dispatch`, arrival/hold, mission idempotency, dispatch ETA |
| `apps/backend-sim/simulator/fleet.py` | `Fleet.dispatch` |
| `apps/backend-sim/telemetry/transport.py` | `Transport.send_dispatch`, loopback implementation |
| `apps/backend-sim/telemetry/mqtt_transport.py` | MQTT `send_dispatch` |
| `apps/backend-sim/simulator/mqtt_runner.py` | robot links subscribe to `cmd`; `SimulatorRunner.on_command` |
| `apps/backend-sim/agents/agent_b.py` | nearest-online fallback, reject unknown/offline LLM choice |
| `apps/backend-sim/agents/orchestrator.py` | send the dispatch command; stop when no robot is online |
| `apps/backend-sim/main.py` | pass transport to orchestrator |
| tests | `test_devices.py`, `test_fleet.py`, `test_loopback_transport.py`, `test_mqtt_transport.py`, `test_mqtt_runner.py`, `test_agents.py`, `test_agent_b_prompt.py`, `test_orchestrator.py`, `test_mqtt_integration.py` |
| docs | `docs/ARCHITECTURE.md`, `HOW_TO_RUN.md` |

---

### Task 1: Robot mission state machine

**Files:**
- Modify: `apps/backend-sim/simulator/devices.py`
- Test: `apps/backend-sim/tests/test_devices.py` (append)

- [x] **Step 1: Write the failing tests** (append to `tests/test_devices.py`)

```python
from simulator.devices import ARRIVED_HOLD_SEC, ROBOT_SPEED
from telemetry.codec import Arrived, DispatchCmd, MissionAccepted


def cmd(mission="m-1", path=None, target="M1"):
    return DispatchCmd(missionId=mission, targetMachineId=target,
                       path=[[2.0, 0.0]] if path is None else path, issuedAt=0)


def fresh_robot():
    r = RobotDevice("R9", (0.0, 0.0), now=0.0)
    r.drain_events()
    return r


def test_dispatch_emits_acceptance_and_dispatch_route():
    r = fresh_robot()
    r.dispatch(cmd(), target_xy=(2.0, 0.0), now=1.0)
    accepted, route = r.drain_events()
    assert isinstance(accepted, MissionAccepted) and accepted.missionId == "m-1"
    assert (route.pathType, route.targetEntityId, route.waypoints) == ("dispatch", "M1", [[2.0, 0.0]])
    assert route.eta == pytest.approx(2.0 / ROBOT_SPEED)


def test_dispatched_is_reported_once_then_robot_drives():
    r = fresh_robot()
    r.dispatch(cmd(), target_xy=(2.0, 0.0), now=1.0)
    t = r.tick(now=1.1, dt=1.0)
    assert (t.status, t.x) == ("dispatched", 0.0)
    t = r.tick(now=2.1, dt=1.0)
    assert (t.status, t.x) == ("moving", 0.5)


def test_arrival_holds_then_resumes_patrol():
    r = fresh_robot()
    r.dispatch(cmd(), target_xy=(2.0, 0.0), now=0.0)
    r.drain_events()
    r.tick(now=0.0, dt=1.0)                      # dispatched
    for i in range(1, 5):                        # 4 x 0.5 = 2.0 units
        t = r.tick(now=float(i), dt=1.0)
    assert (t.status, t.x) == ("arrived", 2.0)
    (arrived,) = r.drain_events()
    assert isinstance(arrived, Arrived) and arrived.missionId == "m-1"
    t = r.tick(now=4.0 + ARRIVED_HOLD_SEC - 0.1, dt=1.0)
    assert (t.status, t.x) == ("arrived", 2.0)   # holds position
    t = r.tick(now=4.0 + ARRIVED_HOLD_SEC, dt=1.0)
    assert t.status == "idle"
    (route,) = r.drain_events()
    assert route.pathType == "idle_patrol"


def test_empty_path_drives_straight_to_the_target():
    r = fresh_robot()
    r.tick(now=0.5, dt=1.0)                       # move a bit along the patrol first: (0.5, 0)
    r.drain_events()
    r.dispatch(cmd(path=[]), target_xy=(0.5, 3.0), now=1.0)
    _, route = r.drain_events()
    assert route.waypoints == [[0.5, 0.0], [0.5, 3.0]]


def test_duplicate_mission_is_ignored_and_new_mission_replaces():
    r = fresh_robot()
    r.dispatch(cmd("m-1"), target_xy=(2.0, 0.0), now=0.0)
    r.drain_events()
    r.dispatch(cmd("m-1"), target_xy=(2.0, 0.0), now=0.5)   # QoS1 redelivery
    assert r.drain_events() == []
    r.dispatch(cmd("m-2", path=[[0.0, 4.0]], target="M2"), target_xy=(0.0, 4.0), now=1.0)
    accepted, route = r.drain_events()
    assert accepted.missionId == "m-2" and route.targetEntityId == "M2"
```

- [x] **Step 2: Run to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_devices.py -v`
Expected: new tests FAIL (`ImportError: cannot import name 'ARRIVED_HOLD_SEC'`).

- [x] **Step 3: Implement**

In `simulator/devices.py`:
- Change the codec import to:

```python
from telemetry.codec import Arrived, DispatchCmd, MachineTelemetry, MissionAccepted, RobotTelemetry, RouteChanged
```
- Below `ROBOT_SPEED`, add:

```python
ARRIVED_HOLD_SEC = 10.0  # robot waits at the machine before resuming patrol
```
- In `RobotDevice.__init__`, before `self._start_patrol(now)`, add:

```python
        self._mission_id: str | None = None
        self._arrived_until: float | None = None
```
- Replace `_start_patrol`, `route_event`, `tick`, `_advance` and add `dispatch`, `_arrive`, `_remaining_distance`:

```python
    def _start_patrol(self, now: float) -> None:
        self._waypoints = patrol_route(self.id, self.home)
        self._index = 0
        self._path_type = "idle_patrol"
        self._target = None
        self._mission_id = None
        self._arrived_until = None
        self.status = "idle"
        self._events.append(self.route_event(now))

    def route_event(self, now: float) -> RouteChanged:
        eta = 0.0 if self._path_type == "idle_patrol" else self._remaining_distance() / ROBOT_SPEED
        return RouteChanged(
            ts=_ms(now), pathType=self._path_type,
            waypoints=[[x, y] for x, y in self._waypoints],
            targetEntityId=self._target, eta=round(eta, 1),
        )

    def dispatch(self, cmd: DispatchCmd, target_xy: tuple[float, float], now: float) -> None:
        if cmd.missionId == self._mission_id:
            return  # QoS 1 may redeliver; missionId makes acceptance idempotent
        path = [(float(x), float(y)) for x, y in cmd.path] or [(self.x, self.y), target_xy]
        self._waypoints = path
        self._index = 0
        self._path_type = "dispatch"
        self._target = cmd.targetMachineId
        self._mission_id = cmd.missionId
        self._arrived_until = None
        self.status = "dispatched"
        self._events.append(MissionAccepted(ts=_ms(now), missionId=cmd.missionId))
        self._events.append(self.route_event(now))

    def tick(self, now: float, dt: float) -> RobotTelemetry:
        self._seq += 1
        reported = self.status
        if self.status == "dispatched":
            self.status = "moving"          # "dispatched" is reported for exactly one tick
        elif self.status == "arrived":
            if now >= self._arrived_until:
                self._start_patrol(now)
                reported = self.status
        else:
            self._advance(ROBOT_SPEED * dt, now)
            reported = self.status          # may have become "arrived"
        return RobotTelemetry(
            ts=_ms(now), seq=self._seq, x=round(self.x, 2), y=round(self.y, 2),
            heading=round(self.heading, 1), status=reported,
        )

    def _arrive(self, now: float) -> None:
        self.status = "arrived"
        self._arrived_until = now + ARRIVED_HOLD_SEC
        self._events.append(Arrived(ts=_ms(now), missionId=self._mission_id))

    def _remaining_distance(self) -> float:
        if not self._waypoints:
            return 0.0
        total, px, py = 0.0, self.x, self.y
        for x, y in self._waypoints[self._index:]:
            total += math.hypot(x - px, y - py)
            px, py = x, y
        return total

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
                    if self._path_type == "idle_patrol":
                        self._index = 0
                    else:
                        self._arrive(now)
                        return
            else:
                self.x += dx / dist * step
                self.y += dy / dist * step
                return
```
(While patrolling, `status` stays `"idle"`, as in 10a.)

- [x] **Step 4: Run to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_devices.py -v`
Expected: all PASS (10a tests included).

- [x] **Step 5: Commit**

```bash
git add apps/backend-sim/simulator/devices.py apps/backend-sim/tests/test_devices.py
git commit -m "feat(simulator): add robot mission state machine (accept, drive, arrive, resume)"
```

---

### Task 2: Fleet.dispatch

**Files:**
- Modify: `apps/backend-sim/simulator/fleet.py`
- Test: `apps/backend-sim/tests/test_fleet.py` (append)

- [x] **Step 1: Write the failing test**

```python
from telemetry.codec import DispatchCmd


def test_dispatch_resolves_target_machine_position():
    f = Fleet(seed=1, now=0.0)
    f.reconcile([ent("R9", "robot", 0, 0), ent("M1", "machine", 0, 3)], now=0.0)
    f.drain_events()
    cmd = DispatchCmd(missionId="m-1", targetMachineId="M1", path=[], issuedAt=0)
    assert f.dispatch("R9", cmd, now=1.0) is True
    _, _, accepted = f.drain_events()[0]
    assert accepted.type == "mission_accepted"
    assert f.devices["R9"]._waypoints[-1] == (0.0, 3.0)


def test_dispatch_rejects_unknown_robot_or_machine():
    f = Fleet(seed=1, now=0.0)
    f.reconcile([ent("R9", "robot"), ent("M1", "machine")], now=0.0)
    bad_target = DispatchCmd(missionId="m-1", targetMachineId="NOPE", path=[], issuedAt=0)
    good = DispatchCmd(missionId="m-2", targetMachineId="M1", path=[], issuedAt=0)
    assert f.dispatch("R9", bad_target, now=0.0) is False
    assert f.dispatch("M1", good, now=0.0) is False      # a machine is not a robot
    assert f.dispatch("R404", good, now=0.0) is False
```

- [x] **Step 2: Run to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_fleet.py -v`
Expected: FAIL — `AttributeError: 'Fleet' object has no attribute 'dispatch'`.

- [x] **Step 3: Implement** (append to `Fleet`; add `DispatchCmd` to the codec import)

```python
    def dispatch(self, robot_id: str, cmd: DispatchCmd, now: float) -> bool:
        robot = self._devices.get(robot_id)
        machine = self._devices.get(cmd.targetMachineId)
        if not isinstance(robot, RobotDevice) or not isinstance(machine, MachineDevice):
            print(f"[fleet] dispatch rejected robot={ascii(robot_id)} target={ascii(cmd.targetMachineId)}", flush=True)
            return False
        robot.dispatch(cmd, machine.home, now)
        return True
```

- [x] **Step 4: Run to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_fleet.py -v` → PASS.

- [x] **Step 5: Commit**

```bash
git add apps/backend-sim/simulator/fleet.py apps/backend-sim/tests/test_fleet.py
git commit -m "feat(simulator): add Fleet.dispatch with target machine resolution"
```

---

### Task 3: `send_dispatch` on both transports

**Files:**
- Modify: `apps/backend-sim/telemetry/transport.py`, `apps/backend-sim/telemetry/mqtt_transport.py`
- Test: `tests/test_loopback_transport.py`, `tests/test_mqtt_transport.py` (append)

- [x] **Step 1: Write the failing tests**

Append to `tests/test_loopback_transport.py`:

```python
from telemetry.codec import DispatchCmd


@pytest.mark.asyncio
async def test_loopback_dispatch_reaches_the_robot():
    store = DeviceStateStore()
    t = LoopbackTransport(store, seed=1, clock=lambda: 0.0)
    await t.publish_entities(DEFAULT_ENTITIES)
    cmd = DispatchCmd(missionId="m-1", targetMachineId="M1", path=[], issuedAt=0)
    assert await t.send_dispatch("R2", cmd) is True
    t.step(now=0.1, dt=0.1)
    assert store.robots_snapshot()["R2"].status == "dispatched"
    assert store.robot_path_detail("R2")["pathType"] == "dispatch"
    assert await t.send_dispatch("M1", cmd) is False
```

Append to `tests/test_mqtt_transport.py`:

```python
from telemetry.codec import DispatchCmd, decode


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
    await t.stop()
```

- [x] **Step 2: Run to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_loopback_transport.py tests/test_mqtt_transport.py -v`
Expected: new tests FAIL (`no attribute 'send_dispatch'`).

- [x] **Step 3: Implement**

`telemetry/transport.py`:
- Import `DispatchCmd` from `telemetry.codec`.
- Add to the `Transport` protocol: `async def send_dispatch(self, robot_id: str, cmd: DispatchCmd) -> bool: ...`
- Add to `LoopbackTransport`:

```python
    async def send_dispatch(self, robot_id: str, cmd: DispatchCmd) -> bool:
        return self._fleet.dispatch(robot_id, cmd, self._clock())
```

`telemetry/mqtt_transport.py`:
- Import `DispatchCmd` from `telemetry.codec` and `device_topic` from `telemetry.topics`.
- Add to `MqttTransport`:

```python
    async def send_dispatch(self, robot_id: str, cmd: DispatchCmd) -> bool:
        """QoS 1, never retained: a reconnecting robot must not replay an old mission.
        Devices use clean sessions, so a command for an offline robot is not queued --
        Agent B never picks offline robots for that reason."""
        client = self._client
        if client is None:
            print(f"[mqtt-bridge] dispatch to {ascii(robot_id)} dropped: broker unavailable", flush=True)
            return False
        try:
            await client.publish(device_topic(self._site, "robot", robot_id, "cmd"), encode(cmd), qos=1, retain=False)
        except aiomqtt.MqttError as e:
            print(f"[mqtt-bridge] dispatch to {ascii(robot_id)} failed: {ascii(str(e))}", flush=True)
            return False
        return True
```

- [x] **Step 4: Run to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_loopback_transport.py tests/test_mqtt_transport.py -v` → PASS.

- [x] **Step 5: Commit**

```bash
git add apps/backend-sim/telemetry/transport.py apps/backend-sim/telemetry/mqtt_transport.py apps/backend-sim/tests/test_loopback_transport.py apps/backend-sim/tests/test_mqtt_transport.py
git commit -m "feat(telemetry): add send_dispatch to loopback and MQTT transports"
```

---

### Task 4: Simulator robots consume `cmd`

**Files:**
- Modify: `apps/backend-sim/simulator/mqtt_runner.py`
- Test: `apps/backend-sim/tests/test_mqtt_runner.py`

- [x] **Step 1: Update the test fake and add tests**

In `tests/test_mqtt_runner.py`:
- Change `FakeLink.__init__` to accept and store `on_command`:

```python
class FakeLink:
    def __init__(self, kind, device_id, on_connected, on_command):
        self.kind, self.device_id = kind, device_id
        self.on_connected, self.on_command = on_connected, on_command
        self.is_up = False
        self.calls: list[str] = []
        self.published: list[tuple[str, object, int]] = []
```
- Change the factory inside `make()` to:

```python
    def factory(kind, device_id, on_connected, on_command):
        link = FakeLink(kind, device_id, on_connected, on_command)
        links[device_id] = link
        return link
```
- Append:

```python
from telemetry.codec import DispatchCmd


@pytest.mark.asyncio
async def test_only_robot_links_get_a_command_handler():
    runner, links = make()
    await runner.on_entities(entities(FleetEntity(id="M1", kind="machine", x=0, z=3),
                                      FleetEntity(id="R1", kind="robot", x=10, z=10)))
    assert links["M1"].on_command is None
    assert links["R1"].on_command is not None


@pytest.mark.asyncio
async def test_command_dispatches_the_robot_and_bad_payloads_are_ignored():
    runner, links = make()
    await runner.on_entities(entities(FleetEntity(id="M1", kind="machine", x=0, z=3),
                                      FleetEntity(id="R1", kind="robot", x=10, z=10)))
    await runner.tick_once(now=0.1, dt=0.1)          # flush creation events
    r1 = links["R1"]
    await r1.on_command(r1, b"{garbage")
    cmd = DispatchCmd(missionId="m-1", targetMachineId="M1", path=[], issuedAt=0)
    await r1.on_command(r1, encode(cmd))
    await runner.tick_once(now=0.2, dt=0.1)
    events = [m for c, m, _ in r1.published if c == "event"]
    assert [e.type for e in events][-2:] == ["mission_accepted", "route_changed"]
```

- [x] **Step 2: Run to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_mqtt_runner.py -v`
Expected: FAIL (factory called with 3 args / no `on_command`).

- [x] **Step 3: Implement**

In `simulator/mqtt_runner.py`:
- Import `DispatchCmd` from `telemetry.codec`.
- `DeviceLink.__init__`: add keyword parameter `on_command: Callable[["DeviceLink", bytes], Awaitable[None]] | None = None` and store `self._on_command = on_command`.
- In `DeviceLink._session`, replace the block from the comment `# Iterating messages is what surfaces...` through the `async for` loop with:

```python
                if self._on_command is not None:
                    await client.subscribe(device_topic(self.site, self.kind, self.device_id, "cmd"), qos=1)
                # Iterating messages is also what surfaces a dropped connection (aiomqtt
                # raises MqttError here), so the reconnect loop notices.
                async for message in client.messages:
                    if self._on_command is not None:
                        payload = message.payload if isinstance(message.payload, (bytes, bytearray)) else b""
                        await self._on_command(self, bytes(payload))
```
- Change `LinkFactory` to:

```python
LinkFactory = Callable[
    [str, str, Callable[[DeviceLink], Awaitable[None]], Callable[[DeviceLink, bytes], Awaitable[None]] | None],
    DeviceLink,
]
```
- In `SimulatorRunner.on_entities`, create links with:

```python
            on_command = self.on_command if device.kind == "robot" else None
            link = self._link_factory(device.kind, device_id, self.on_link_connected, on_command)
```
- Add to `SimulatorRunner`:

```python
    async def on_command(self, link: DeviceLink, payload: bytes) -> None:
        try:
            cmd = decode(DispatchCmd, payload)
        except ValueError as e:
            print(f"[simulator] ignoring bad command for {ascii(link.device_id)}: {ascii(str(e))[:200]}", flush=True)
            return
        accepted = self._fleet.dispatch(link.device_id, cmd, self._clock())
        print(f"[simulator] cmd {ascii(cmd.missionId)} -> {ascii(link.device_id)} accepted={accepted}", flush=True)
```
- In `main()`, change `link_factory` to:

```python
    def link_factory(kind, device_id, on_connected, on_command):
        return DeviceLink(site=site, kind=kind, device_id=device_id, on_connected=on_connected,
                          on_command=on_command, host=host, port=port, keepalive=keepalive)
```

- [x] **Step 4: Run to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_mqtt_runner.py -v && .venv/Scripts/python.exe -m pytest -q` → all PASS.

- [x] **Step 5: Commit**

```bash
git add apps/backend-sim/simulator/mqtt_runner.py apps/backend-sim/tests/test_mqtt_runner.py
git commit -m "feat(simulator): robot links subscribe to their cmd topic and accept missions"
```

---

### Task 5: Agent B fallback + orchestrator sends the command

**Files:**
- Modify: `apps/backend-sim/agents/agent_b.py`, `apps/backend-sim/agents/orchestrator.py`, `apps/backend-sim/main.py`
- Test: `tests/test_agents.py`, `tests/test_agent_b_prompt.py`, `tests/test_orchestrator.py`

- [x] **Step 1: Write/adjust the failing tests**

In `tests/test_agents.py`, replace `test_parse_agent_b_fallback` with:

```python
def test_parse_agent_b_fallback_uses_given_robot():
    result = parse_agent_b_response("cannot determine", fallback_robot_id="R2")
    assert result.robotId == "R2"
    assert result.fallback is True


from agents.agent_b import nearest_available_robot


def test_nearest_available_robot_prefers_idle_then_distance_and_skips_offline():
    robots = {
        "R1": {"x": 0, "y": 0, "status": "offline"},
        "R2": {"x": 9, "y": 9, "status": "idle"},
        "R3": {"x": 1, "y": 1, "status": "moving"},
    }
    assert nearest_available_robot((0.0, 0.0), robots) == "R2"
    robots["R2"]["status"] = "offline"
    assert nearest_available_robot((0.0, 0.0), robots) == "R3"
    robots["R3"]["status"] = "offline"
    assert nearest_available_robot((0.0, 0.0), robots) is None
```

Append to `tests/test_agent_b_prompt.py`:

```python
class FixedClient(FakeClient):
    def __init__(self, text):
        super().__init__()
        outer = self

        class Messages:
            async def create(self, **kwargs):
                outer.prompts.append(kwargs["messages"][0]["content"])

                class R:
                    content = [type("C", (), {"text": text})()]
                return R()

        self.messages = Messages()


@pytest.mark.asyncio
async def test_llm_choosing_an_offline_robot_falls_back_to_nearest_online():
    client = FixedClient('{"robotId":"R1","path":[[0,0]],"eta_seconds":1}')
    robots = {"R1": {"x": 0, "y": 0, "status": "offline"}, "R2": {"x": 2, "y": 2, "status": "idle"}}
    plan = await run_agent_b("M1", (0.0, 0.0), report(), robots, client)
    assert plan.robotId == "R2" and plan.fallback is True


@pytest.mark.asyncio
async def test_no_online_robot_returns_empty_plan_without_calling_llm():
    client = FakeClient()
    plan = await run_agent_b("M1", (0.0, 0.0), report(), {"R1": {"x": 0, "y": 0, "status": "offline"}}, client)
    assert plan.robotId == "" and plan.fallback is True
    assert client.prompts == []
```

Append to `tests/test_orchestrator.py`:

```python
class FakeTransport:
    def __init__(self, ok=True):
        self.sent = []
        self._ok = ok

    async def send_dispatch(self, robot_id, cmd):
        self.sent.append((robot_id, cmd))
        return self._ok


def patch_agents(monkeypatch, robot_id="R2"):
    async def fake_a(machine_id, history, client):
        return AnomalyReport(severity="high", classification="x", affected_components=[], confidence=0.9)

    async def fake_b(machine_id, machine_pos, report, robot_states, client):
        return DispatchPlan(robotId=robot_id, path=[[2, 2]], eta_seconds=1.0, fallback=not robot_id)

    async def fake_c(machine_id, report, dispatch, client):
        return {"recommendation": "immediate_repair", "rationale": "", "fallback": False}

    monkeypatch.setattr(orch_mod, "run_agent_a", fake_a)
    monkeypatch.setattr(orch_mod, "run_agent_b", fake_b)
    monkeypatch.setattr(orch_mod, "run_agent_c", fake_c)


@pytest.mark.asyncio
async def test_dispatch_command_is_sent_to_the_chosen_robot(monkeypatch):
    patch_agents(monkeypatch)
    latest = LatestSnapshot()
    latest.set(snapshot())
    transport = FakeTransport()
    await AgentOrchestrator(EventBus(), FakeGateway({"M1": (3.0, 4.0)}), latest, transport=transport)._run_chain("M1")
    (robot_id, cmd), = transport.sent
    assert robot_id == "R2" and cmd.targetMachineId == "M1" and cmd.path == [[2.0, 2.0]]
    assert cmd.missionId.startswith("m-")


@pytest.mark.asyncio
async def test_undelivered_dispatch_is_reported(monkeypatch):
    patch_agents(monkeypatch)
    latest = LatestSnapshot()
    latest.set(snapshot())
    gw = FakeGateway({"M1": (3.0, 4.0)})
    await AgentOrchestrator(EventBus(), gw, latest, transport=FakeTransport(ok=False))._run_chain("M1")
    assert any(m["type"] == "agent_event" and m["payload"]["agentId"] == "B"
               and m["payload"]["status"] == "error" for m in gw.sent)


@pytest.mark.asyncio
async def test_no_online_robot_stops_before_dispatch(monkeypatch):
    patch_agents(monkeypatch, robot_id="")
    latest = LatestSnapshot()
    latest.set(snapshot())
    gw = FakeGateway({"M1": (3.0, 4.0)})
    transport = FakeTransport()
    await AgentOrchestrator(EventBus(), gw, latest, transport=transport)._run_chain("M1")
    assert transport.sent == []
    assert not any(m["type"] == "robot_dispatch" for m in gw.sent)
```

- [x] **Step 2: Run to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agents.py tests/test_agent_b_prompt.py tests/test_orchestrator.py -v`
Expected: new tests FAIL.

- [x] **Step 3: Implement agent B**

In `agents/agent_b.py`:
- Add `import math`.
- Replace `parse_agent_b_response` with:

```python
def parse_agent_b_response(text: str, fallback_robot_id: str = "") -> DispatchPlan:
    match = re.search(r'\{.*\}', text, re.DOTALL)
    if not match:
        return DispatchPlan(robotId=fallback_robot_id, path=[], eta_seconds=10.0, fallback=True)
    try:
        data = json.loads(match.group())
        return DispatchPlan(
            robotId=data["robotId"],
            path=data.get("path", []),
            eta_seconds=float(data.get("eta_seconds", 10.0)),
            reasoning=data.get("reasoning", ""),
        )
    except Exception:
        return DispatchPlan(robotId=fallback_robot_id, path=[], eta_seconds=10.0, fallback=True)


def nearest_available_robot(machine_pos: tuple[float, float], robot_states: dict) -> str | None:
    """Idle robots first, then any other online robot; nearest wins. Offline robots never."""
    online = [(rid, s) for rid, s in robot_states.items() if s.get("status") != "offline"]
    if not online:
        return None
    mx, my = machine_pos
    return min(
        online,
        key=lambda item: (item[1].get("status") != "idle", math.hypot(item[1]["x"] - mx, item[1]["y"] - my)),
    )[0]
```
- Replace the body of `run_agent_b` (keep the signature from 10a) with:

```python
    fallback_id = nearest_available_robot(machine_pos, robot_states)
    if fallback_id is None:
        return DispatchPlan(robotId="", path=[], eta_seconds=0.0, reasoning="no online robot", fallback=True)
    idle_robots = [
        {"id": rid, "x": robot_states[rid]["x"], "y": robot_states[rid]["y"]}
        for rid in robot_states
        if robot_states[rid].get("status") == "idle"
    ] or [{"id": fallback_id, "x": robot_states[fallback_id]["x"], "y": robot_states[fallback_id]["y"]}]
    candidate_ids = {r["id"] for r in idle_robots}
    fallback_eta = math.hypot(robot_states[fallback_id]["x"] - machine_pos[0],
                              robot_states[fallback_id]["y"] - machine_pos[1]) / 0.5  # simulator ROBOT_SPEED

    def fallback() -> DispatchPlan:
        return DispatchPlan(robotId=fallback_id, path=[], eta_seconds=round(fallback_eta, 1), fallback=True)

    prompt = f"""You are a factory floor robot dispatch system.

Factory grid: 20x20 units.
Faulted machine: {machine_id} at position {machine_pos}.
Anomaly: {report.classification} (severity: {report.severity})

Available idle robots:
{json.dumps(idle_robots, separators=(",", ":"))}

Select the nearest idle robot and compute a direct waypoint path (3-5 waypoints) to the machine.
Return ONLY valid JSON:
{{"robotId": "<id>", "path": [[x,y],...], "eta_seconds": <float>, "reasoning": "<brief>"}}"""

    try:
        async with asyncio.timeout(60):
            print(f"\n[Agent B] REQUEST machine={machine_id}\n{prompt}\n")
            response = await client.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=256,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = response.content[0].text
            print(f"[Agent B] RESPONSE\n{raw}\n")
            plan = parse_agent_b_response(raw, fallback_id)
    except Exception:
        return fallback()
    if plan.fallback or plan.robotId not in candidate_ids:
        return fallback()   # unparseable, hallucinated, or not an available robot
    return plan
```
(Keep `model=` and the prompt text exactly as they were in the file before this task if they differ from the above — only the robot selection logic changes. Check with `git diff` before committing.)

- [x] **Step 4: Implement the orchestrator change**

In `agents/orchestrator.py`:
- Add imports: `import uuid` and `from telemetry.codec import DispatchCmd`.
- `__init__` gains a trailing parameter `transport=None`, stored as `self._transport = transport`.
- Replace everything from `await self._emit("B", "complete" ...` through the `robot_dispatch` broadcast with:

```python
        if not dispatch.robotId:
            await self._emit("B", "error", "No online robot available")
            return
        await self._emit("B", "complete" if not dispatch.fallback else "error",
                         f"Dispatching {dispatch.robotId} → {machine_id} (ETA {dispatch.eta_seconds:.0f}s)")

        await self._gateway.broadcast({
            "type": "robot_dispatch",
            "payload": {
                "robotId": dispatch.robotId,
                "targetMachineId": machine_id,
                "path": dispatch.path,
                "estimatedArrival": dispatch.eta_seconds,
            }
        })
        if self._transport is not None:
            cmd = DispatchCmd(
                missionId=f"m-{uuid.uuid4().hex[:8]}",
                targetMachineId=machine_id,
                path=dispatch.path,
                issuedAt=int(time.time() * 1000),
            )
            if not await self._transport.send_dispatch(dispatch.robotId, cmd):
                await self._emit("B", "error", f"Dispatch to {dispatch.robotId} not delivered")
```
(The `→` in the existing summary string is sent over WebSocket, not printed — leave it.)

In `main.py` change the orchestrator construction to:

```python
orchestrator = AgentOrchestrator(bus, gateway, latest_snapshot, detail_sim, transport)
```

- [x] **Step 5: Run to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest -q` → all PASS.

- [x] **Step 6: Commit**

```bash
git add apps/backend-sim/agents apps/backend-sim/main.py apps/backend-sim/tests/test_agents.py apps/backend-sim/tests/test_agent_b_prompt.py apps/backend-sim/tests/test_orchestrator.py
git commit -m "feat(agents): send dispatch over the transport, fall back to nearest online robot"
```

---

### Task 6: Live-broker round trip, end-to-end check, docs, finish

**Files:**
- Modify: `apps/backend-sim/tests/test_mqtt_integration.py`, `docs/ARCHITECTURE.md`, `HOW_TO_RUN.md`

- [ ] **Step 1: Add the live round-trip test** (append to `tests/test_mqtt_integration.py`)

```python
from telemetry.codec import DispatchCmd, decode  # noqa: E402


@pytest.mark.asyncio
async def test_bridge_command_reaches_robot_link():
    s = site()
    received: list[bytes] = []

    async def on_command(link, payload):
        received.append(payload)

    link = DeviceLink(site=s, kind="robot", device_id="R1", on_connected=noop,
                      on_command=on_command, host=HOST)
    link.start()
    assert await wait_for(lambda: link.is_up)
    await asyncio.sleep(0.3)   # let the cmd subscription settle
    bridge = MqttTransport(DeviceStateStore(), site=s, host=HOST)
    await bridge.start()
    assert await wait_for(lambda: bridge.broker_state == "connected")
    cmd = DispatchCmd(missionId="m-it", targetMachineId="M1", path=[[1, 1]], issuedAt=1)
    assert await bridge.send_dispatch("R1", cmd) is True
    assert await wait_for(lambda: received)
    assert decode(DispatchCmd, received[0]) == cmd
    await bridge.stop()
    await link.stop(clear=True)
```

- [ ] **Step 2: Run it in compose**

```bash
docker compose up -d --build
docker compose run --rm -e SDF_MQTT_TEST_HOST=mosquitto api uv run --group dev pytest -m mqtt -v
```
Expected: 4 PASS.

- [ ] **Step 3: End-to-end observation**

With the stack up and `pnpm --filter @sdf/host-twin dev` running, open `http://localhost:3000` and wait for the next automatic fault (scheduler: 60–120s). Confirm: the agent panel runs A→B→C; the chosen robot leaves its patrol, drives to the machine, stops (`arrived`), and resumes patrol after ~10s; `docker compose logs simulator | grep cmd` shows `accepted=True`. Then `docker exec sdf-mosquitto mosquitto_pub -t sdf/local/sim/chaos -m '{"deviceId":"R1","action":"crash"}'` and confirm the next dispatch never selects R1 while it is gray. Revive with `"action":"revive"`. Without `ANTHROPIC_API_KEY`, agent B falls back to the nearest online robot with a straight-line path — that is expected and still exercises the command path.

- [ ] **Step 4: Docs**
  - `docs/ARCHITECTURE.md`: add the dispatch flow (Agent B → `robot_dispatch` WS broadcast + `DispatchCmd` on `sdf/{site}/robot/{id}/cmd`, QoS 1, idempotent by `missionId`, clean device sessions → offline robots excluded) and the robot state machine (`idle` patrol → `dispatched` (1 tick) → `moving` → `arrived` (10s hold) → `idle`).
  - `HOW_TO_RUN.md`: how to watch commands: `docker exec sdf-mosquitto mosquitto_sub -v -t 'sdf/local/robot/+/cmd' -t 'sdf/local/robot/+/event'`.

- [ ] **Step 5: Final verification**

```bash
cd apps/backend-sim && .venv/Scripts/python.exe -m pytest -q && cd ../..
docker compose run --rm -e SDF_MQTT_TEST_HOST=mosquitto api uv run --group dev pytest -m mqtt -v
pnpm --filter @sdf/host-twin typecheck && pnpm --filter @sdf/host-twin test && pnpm --filter @sdf/host-twin lint
```
All must pass. Walk spec §13 10b checklist and note the evidence for each item.

- [ ] **Step 6: Commit and push**

```bash
git add apps/backend-sim/tests/test_mqtt_integration.py docs/ARCHITECTURE.md HOW_TO_RUN.md
git commit -m "docs(phase10b): document MQTT dispatch flow; add live cmd round-trip test"
git push
```
