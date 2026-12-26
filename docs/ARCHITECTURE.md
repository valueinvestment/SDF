# System Architecture
# SDF Digital Twin Multi-Agent Simulator

**Date:** 2026-06-08 (original) — **fact-checked against code and corrected 2026-08-07**
**Version:** 1.4

> **2026-08-07 accuracy pass:** this document was written before the Turborepo/pnpm
> monorepo migration and the Phase 0–9 plugin platform work, and had drifted from the
> code in several places (some since the original write, some introduced by later
> refactors). Every claim below was re-verified against `main` at commit `87ab8ee`.
> Corrected claims are marked **[corrected]** with the old claim kept in a blockquote
> for context. Claims that can't be checked from the repo alone (e.g. third-party
> service behavior) are marked **[unverifiable from code]**.

---

## 1. Overview

Two independently deployed services communicate over a single persistent WebSocket connection. The backend is the single source of truth for all factory state; the frontend is a pure consumer and renderer.

```
┌─────────────────────────────────────────────────────────┐
│                     FRONTEND (Vercel)                   │
│  Next.js 14 + TypeScript                                │
│                                                         │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  │
│  │  Three.js    │  │   ECharts    │  │  Agent Panel │  │
│  │  (WebGL)     │  │  (Canvas)    │  │  (React DOM) │  │
│  │  60fps loop  │  │  unthrottled │  │  event-driven│  │
│  │              │  │  (≤10Hz, no  │  │              │  │
│  │              │  │   gate — see │  │              │  │
│  │              │  │   §3.1)      │  │              │  │
│  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘  │
│         │                 │                  │          │
│         └─────────────────┴──────────────────┘          │
│                           │                             │
│                    Zustand Store                        │
│                    (robot positions ARE written here     │
│                     too — see §3.1)                      │
│                           │                             │
│                    useWebSocket hook                    │
│                    (RAF drain queue — sensor_update      │
│                     bypasses it, see §3.2)               │
└───────────────────────────┬─────────────────────────────┘
                            │ WebSocket (wss://) — bidirectional
                            │ backend→frontend: 10Hz sensor stream, agent events
                            │ frontend→backend: sync_entities on connect / entity change
┌───────────────────────────┴─────────────────────────────┐
│                     BACKEND (Railway)                   │
│  FastAPI + Python + asyncio                             │
│                                                         │
│  ┌──────────────────────────────────────────────────┐   │
│  │  transport (loopback|mqtt) → DeviceStateStore    │   │
│  │  → DeviceStoreCollector → CollectorRegistry       │   │
│  │  → PipelineRegistry.run() per tick                │   │
│  │  - dynamic entity list (synced from frontend)    │   │
│  │  - default: 5 machines + 3 robots                │   │
│  │  - fault injection: Fleet scheduler (simulator   │   │
│  │    process), one machine at a time — see §2.3   │   │
│  └─────────────────────┬────────────────────────────┘   │
│                        │                                │
│                   EventBus (asyncio.Queue)              │
│                  /              \                       │
│  ┌──────────────┘                └────────────────┐     │
│  │  WebSocketGateway              AgentOrchestrator│     │
│  │  + entity registry (id→category)  (on ANOMALY)  │     │
│  └──────────────────────         └────────┬────────┘     │
│                                           │             │
│                                  Agent A → B → C        │
│                                  (Claude API calls)     │
└─────────────────────────────────────────────────────────┘
                                           │
                              ┌────────────┴────────────┐
                              │    Anthropic Claude API  │
                              │    claude-sonnet-4-6     │
                              └─────────────────────────┘
```

---

## 2. Backend Architecture

### 2.1 Process Model

Single Python process. All components run as `asyncio` tasks within one event loop — no threads, no subprocesses.

**[corrected]** — the task list was incomplete; two tasks (the 2Hz detail stream and the plugin hot-reload watcher) existed in the codebase but weren't in this diagram, and `broadcast_loop()`'s actual job has changed (see §2.2).

```
FastAPI process (uvicorn)
│
├── collector_registry.start_all()          ← per-Collector background poll tasks (10Hz default)
├── asyncio task: simulation_loop()         ← 10Hz tick: reads collector cache, runs pipeline, broadcasts
├── asyncio task: broadcast_loop()          ← drains EventBus (no longer forwards to WS — see §2.2)
├── asyncio task: orchestrator.start()      ← listens for "anomaly_detected"
│     └── asyncio.create_task: _run_chain()  ← spawned per anomaly, non-blocking
├── asyncio task: detail_loop()             ← 2Hz, streams to subscribe_detail clients
└── asyncio task: dynamic_loader_loop()     ← watches plugins/uploaded/ for hot-reloadable
                                                Collectors/PipelineStages (5s poll)
```
(`apps/backend-sim/main.py:138-146`)

### 2.2 EventBus

In-process pub/sub using `asyncio.Queue`. Publishers call `bus.publish(event)`. Subscribers call `bus.subscribe()` which returns a dedicated `Queue` instance — each subscriber gets its own queue, so slow consumers (e.g., orchestrator running Claude API calls) cannot block the broadcast loop.

```python
class EventBus:
    def __init__(self):
        self._queues: list[asyncio.Queue] = []

    def subscribe(self) -> asyncio.Queue: ...
    async def publish(self, event: Any) -> None: ...
```
(`apps/backend-sim/gateway/event_bus.py` — verified line-for-line)

**Event types:**
| Event type | Publisher | Subscriber(s) |
|---|---|---|
| `sensor_update` | `simulation_loop` | `broadcast_loop` (see correction below) |
| `anomaly_detected` | `simulation_loop` | `AgentOrchestrator` |

**[corrected]** — the doc previously implied `broadcast_loop` is what pushes `sensor_update` out to WebSocket clients. It isn't, anymore: `simulation_loop` calls `gateway.broadcast(msg)` **directly** (`main.py:97`) and *also* publishes the same message to the bus (`main.py:98`, comment: `# still notify orchestrator`). `broadcast_loop` (`main.py:103-109`) only does `await q.get()` in a loop and discards the result — its comment says outright: `# drain bus; sensor_update is already broadcast directly in simulation_loop`. Its real job today is preventing that subscriber queue from growing unbounded, not routing messages to clients. The `AgentOrchestrator`'s subscriber queue also receives `sensor_update` events but ignores them (`orchestrator.py:26` only matches `"anomaly_detected"`).

### 2.3 Devices and telemetry transport

**[rewritten for Phase 10]** — `SensorSimulator` (`simulator/sensor_simulator.py`) no
longer exists. Sensor/position data now comes from standalone **devices** that publish
telemetry over a pluggable **transport** (loopback, in-process, or MQTT, out-of-process)
into a single **`DeviceStateStore`**, which `DeviceStoreCollector` feeds into the same
`CollectorRegistry` → `PipelineRegistry` → `simulation_loop` path §2.1/§2.2 already
describe. Full design rationale: `docs/superpowers/specs/2026-12-06-phase10-mqtt-telemetry-design.md`
(§4–§10); measured latencies: `docs/measurements/phase10.md`.

**Devices** (`simulator/devices.py`) — pure, time-injected logic (`tick(now, dt)`), no
I/O:
- `MachineDevice`: emits `vibration`/`temperature`/`current` + `status`. Normal range
  vibration 20–80 Hz, temperature 40–90°C, current 5–30A; fault range vibration
  120–200 Hz, temperature 110–150°C, current 40–60A. `start_fault(now, duration)` is
  called by the fleet-wide fault scheduler below, not by the device itself.
- `RobotDevice`: follows a closed-loop patrol (`DEFAULT_PATROLS` for `R1`–`R3`, a 4-point
  square offset from home for any other robot) or a dispatched path, at `ROBOT_SPEED =
  0.5 units/s`. Emits `route_changed`/`mission_accepted`/`arrived` events in addition to
  position telemetry (§7).

**Fleet** (`simulator/fleet.py`) — owns the device set and the fault scheduler.
`reconcile(entities, now)` adds/removes devices and updates home positions from the
frontend's entity list. **Fault injection keeps the pre-Phase-10 rule** (one machine at a
time, every 60–120s, lasting 30s, picked from the live machine list) — now scheduled
fleet-wide instead of per-machine, specifically so moving it out of the api process
doesn't multiply agent-chain (LLM) runs by the machine count.

**Simulator process** (`simulator/mqtt_runner.py`) — the entry point for MQTT mode:
subscribes to `fleet/entities` to reconcile the `Fleet`, manages one `aiomqtt` client per
device (connect/publish/disconnect lifecycle, LWT), handles `sim/chaos` (crash/revive,
only when `SIM_CHAOS_ENABLED=1`), and publishes telemetry/status/event at 10Hz. In
**loopback mode** (the default — no broker needed) `LoopbackTransport` runs the same
`Fleet` inside the `api` process at 10Hz and writes straight into `DeviceStateStore`,
skipping MQTT entirely.

**Topics, payloads, QoS** (spec §5):

| Topic | Direction | QoS | retained | Why |
|---|---|---|---|---|
| `sdf/{site}/{kind}/{id}/telemetry` | device→api | 0 | no | 10Hz, only the latest value matters; a dropped sample is stale by the next tick anyway |
| `sdf/{site}/{kind}/{id}/status` | device (incl. LWT)→api | 1 | yes | rare transitions + a late subscriber (restarted bridge) must learn current state immediately |
| `sdf/{site}/{kind}/{id}/event` | device→api | 1 | no | `route_changed`/`mission_accepted`/`arrived` — rare, must not be lost |
| `sdf/{site}/robot/{id}/cmd` | api→device | 1 | no | dispatch must not be lost; never retained, so a reconnecting device doesn't replay a stale mission |
| `sdf/{site}/fleet/entities` | api→simulator | 1 | yes | desired device set; retained so a restarted simulator recovers it immediately |
| `sdf/{site}/sim/chaos` | measurement script→simulator | 1 | no | `crash`/`revive`, only processed when `SIM_CHAOS_ENABLED=1` |

**Offline detection — `DeviceStateStore` rules** (spec §6.1), checked in order:
1. Device not in the known entity list → ignored (`unknown_device_msgs` counter only).
2. Known but telemetry never received → omitted from the snapshot (same as the old "not yet collected" behavior).
3. Last reported status is `offline` and no telemetry since → **offline**.
4. No telemetry for `SDF_STALE_SEC` (default 1.0s), measured by the api's own receive clock (monotonic, not device time) → **offline**.
5. Otherwise → whatever status the device last reported.

Offline machines keep their last sensor values with `status="offline"`; offline robots
keep their last position/heading with `status="offline"` (the frontend renders them
greyed out and motionless — §3.1). Recovery requires a fresh telemetry sample, not just
an `online` status message.

**Dispatch over MQTT** (Phase 10b, spec §5/§7/§11) — the agent chain's dispatch decision
reaches the chosen robot as a command, not just as a WebSocket animation hint:

1. Agent B picks a robot (§5.3) from the latest broadcast snapshot; robots whose status is
   `offline` are never candidates. If no robot is online the chain stops with a B error.
2. The orchestrator broadcasts `robot_dispatch` (frontend animation/panel), then calls
   `transport.send_dispatch(robotId, DispatchCmd{missionId, targetMachineId, path, issuedAt})`.
   A `False` return (MQTT: broker unavailable, PUBACK timeout or invalid id; loopback: the
   fleet rejected the robot/target) is surfaced as an `agent_event {B, error, "Dispatch to … not delivered"}`.
3. **MQTT mode:** `MqttTransport.send_dispatch` publishes to `sdf/{site}/robot/{id}/cmd`
   at QoS 1, `retain=False`, with a bounded PUBACK wait (`DISPATCH_TIMEOUT`).
   **Loopback mode:** `LoopbackTransport.send_dispatch` calls `Fleet.dispatch` in-process.
4. In the simulator, each robot's `DeviceLink` subscribes to its own `cmd` topic (QoS 1)
   right after announcing `online`. `SimulatorRunner.on_command` decodes the payload and
   calls `Fleet.dispatch`, which resolves the target machine's position and logs
   `[simulator] cmd <missionId> -> <robotId> accepted=<bool>`. Undecodable payloads and
   unknown robot/machine ids are logged and dropped.
5. Device links use **clean sessions**, so a command addressed to an offline robot is not
   queued by the broker for later — which is why Agent B excludes offline robots instead
   of relying on redelivery. QoS 1 can still redeliver to a live robot; acceptance is
   **idempotent by `missionId`** (a repeated `missionId` is ignored).

**Robot state machine** (`RobotDevice`, reported in telemetry `status`):

```
idle (patrol loop) --dispatch--> dispatched (exactly 1 tick) --> moving (drives the path)
      ^                                                              |
      |                                                      reaches last waypoint
      +--- route_changed(idle_patrol) <-- arrived (held ARRIVED_HOLD_SEC = 10s) <--+
```

Events on `.../event` (QoS 1): on accept, `mission_accepted{missionId}` then
`route_changed{pathType:"dispatch", waypoints, targetEntityId, eta}`; on arrival
`arrived{missionId}`; when the hold ends, `route_changed{pathType:"idle_patrol"}`. An empty
`path` (Agent B fallback) means a straight line from the robot's current position to the
machine. A new dispatch while `moving` or `arrived` replaces the current mission.

**Robot motion is now backend-owned**, not frontend-owned. In live mode the frontend
renders whatever position the device reports; it no longer runs its own patrol
simulation except in demo mode (§3.1, §8).

**Removed/replaced**: `simulator/sensor_simulator.py` → `simulator/devices.py` +
`simulator/fleet.py`. `plugins/simulator_collector.py` → `telemetry/collector.py`
(`DeviceStoreCollector`). `plugins/installed.py` now registers `DeviceStoreCollector`
only. `CollectorRegistry`'s machine-ownership conflict check (§2.7/`plugins/collector_registry.py`)
is checked against each collector's **live** `machine_ids` (a property, not a
registration-time snapshot), since `DeviceStoreCollector.machine_ids` changes as devices
come and go.

### 2.4 DetailSimulator

Generates 2Hz machine wear/thermal detail, streamed only to clients subscribed to a specific entity (`subscribe_detail` / `unsubscribe_detail`). Key behaviors:

- **Machine detail**: per-component wear bars, thermal grid, operation rate
- **Dynamic machines**: `sync_machines(machine_ids)` adds new entries to the wear model, removes departed ones

**[corrected for Phase 10]** — the robot half of this class (`sync_robots()`,
`has_robot()`, `get_robot_path()`) was **removed**. Robot path detail now comes from
`DeviceStateStore.robot_path_detail()` (§2.3), built from the route the robot device
itself last published (`route_changed` event), not from a hardcoded square pattern
derived from entity position. `detail_loop` (`main.py`) calls `detail_sim.get_machine_detail()`
for machines and `store.robot_path_detail()` for robots — two different sources for the
same `machine_detail`/`robot_path` message types.

### 2.5 WebSocketGateway

Manages WebSocket connections and routes inbound client messages.

**Inbound message handlers:**

| Message type | Action |
|---|---|
| `subscribe_detail` | Start streaming detail data for `entityId` to this client |
| `unsubscribe_detail` | Stop streaming detail data to this client |
| `sync_entities` | Reconcile simulator + detail simulator state; update entity registry |

**Verified** — `apps/backend-sim/gateway/ws_gateway.py:28-33` matches exactly, no other inbound types handled.

**Entity registry** (`_entity_registry: dict[str, str]`) — maintained on each `sync_entities` call. Maps `entity_id → "machine" | "robot"`. Used by `get_entity_category(entity_id)`.

**[corrected]** — the doc said this registry is used *"instead of fragile ID-prefix matching (`startswith("M")`)"*, implying the prefix check was removed. It wasn't: `get_entity_category()` (`ws_gateway.py:59-69`) checks the registry first and **falls back to the same `startswith("M")`/`startswith("R")` prefix check** for any entity not yet seen by `sync_entities` (e.g., briefly around startup, before the frontend's first sync lands). The registry is the primary path and the prefix check is a deliberate fallback, not a full replacement.

### 2.6 AgentOrchestrator

Runs `agent_a → agent_b → agent_c` as a non-blocking `asyncio.create_task()`. The simulation loop and WebSocket broadcast continue at full speed during agent chain execution.

Chain execution emits WebSocket messages at each step (`apps/backend-sim/agents/orchestrator.py:56-109`):
1. `alert` → frontend shows AlertBanner
2. `agent_event {A, running}` → Agent Panel shows spinner
3. `agent_event {A, complete, summary}` → Agent Panel shows result
4. **[corrected — step added]** `component_fault` → machine mesh shows the faulted
   component, **only if** Agent A returned `affected_components` and wasn't a fallback
   response (`orchestrator.py:76-87`). The original 8-step list omitted this message
   entirely.
5. `agent_event {B, running}` → ...
6. `agent_event {B, complete, summary}`
7. `robot_dispatch` → Three.js animates robot; **[Phase 10b]** immediately followed by
   `transport.send_dispatch(...)` (a `DispatchCmd` to the robot — §2.3 "Dispatch over MQTT").
   If it is not delivered, an extra `agent_event {B, error}` is emitted; the chain continues to C.
8. `agent_event {C, running}`
9. `agent_event {C, complete, summary}` → RICE report visible

### 2.7 File Structure

**[corrected]** — this section described the pre-monorepo layout (`backend/` at repo
root). The actual path is `apps/backend-sim/`, and the plugin system (`plugins/`, 9
files) and most of the test suite (13 files, not 3) were missing entirely.

```
apps/backend-sim/
├── main.py                    # FastAPI app, lifespan wiring, simulation/detail/broadcast/dynamic-loader loops
├── pyproject.toml             # uv-managed dependencies
├── Dockerfile, .dockerignore  # ← Phase 10: shared api/simulator image (command differs per service)
├── gateway/
│   ├── event_bus.py           # asyncio.Queue pub/sub
│   └── ws_gateway.py          # WebSocket manager + entity registry + sync_entities handler
├── simulator/
│   ├── models.py              # Pydantic: MachineState, RobotState, SensorSnapshot
│   ├── devices.py              # ← Phase 10: MachineDevice/RobotDevice, pure tick(now, dt) logic
│   ├── fleet.py                # ← Phase 10: Fleet (reconcile + fault scheduler), DEFAULT_ENTITIES
│   ├── mqtt_runner.py          # ← Phase 10: simulator process entry point (per-device MQTT clients)
│   └── detail_simulator.py    # 2Hz machine wear/thermal (robot path moved to telemetry/store.py — §2.4)
├── telemetry/                   # ← Phase 10: transport-agnostic device state pipeline
│   ├── topics.py                # topic build/parse, subscription patterns (spec §5)
│   ├── codec.py                 # payload pydantic models + encode/decode
│   ├── store.py                 # DeviceStateStore: offline detection, snapshots, robot route (§2.3, §6.1)
│   ├── snapshot.py              # LatestSnapshot holder read by the agent chain
│   ├── transitions.py           # fault-entered/left detection between ticks
│   ├── backoff.py               # exponential backoff (1s→30s, ±20% jitter), pure function
│   ├── transport.py             # Transport protocol + LoopbackTransport
│   ├── mqtt_transport.py        # MqttTransport: aiomqtt subscribe/reconnect/publish
│   ├── reconnect.py             # shared reconnect loop (bridge, device links, sim control)
│   ├── factory.py               # env vars → Transport instance
│   └── collector.py             # DeviceStoreCollector (Collector protocol over DeviceStateStore)
├── plugins/
│   ├── contracts.py            # Collector / PipelineStage protocols
│   ├── collector_registry.py   # polls registered Collectors; ownership checked against live machine_ids
│   ├── pipeline_registry.py    # runs registered PipelineStages over collected state
│   ├── installed.py            # registers DeviceStoreCollector (← Phase 10: replaces SimulatorCollector)
│   ├── dynamic_loader.py       # hot-loads .py files dropped into plugins/uploaded/
│   ├── error_detection.py      # diffs plugin error counts, emits plugin_error events
│   └── errors.py
├── agents/
│   ├── orchestrator.py        # Chain coordinator (guards against removed machines)
│   ├── agent_a.py             # Diagnostic (Claude API)
│   ├── agent_b.py             # Routing (Claude API)
│   └── agent_c.py             # RICE Decision (Claude API)
├── scripts/measure/            # ← Phase 10: e2e_latency.py, disconnect_latency.py, stats.py (docs/measurements/phase10.md)
└── tests/                      # see apps/backend-sim/tests/
```

---

## 3. Frontend Architecture

### 3.1 Three-Layer Rendering Model

The frontend has three independent rendering layers.

**[corrected]** — the update triggers for the sensor-chart row and the robot-position
claim below it were wrong. Full trace with file:line citations lives in
`docs/INTERVIEW_HOTPATH.md`; summary here.

| Layer | Technology | Update Trigger | State Path |
|---|---|---|---|
| 3D Factory Floor | Three.js (WebGL) | `requestAnimationFrame` (60fps) | `useRef` for meshes; polls `store.getState()` every frame (not a subscription) |
| Sensor Charts | ECharts (Canvas) | Zustand subscription, **no throttle** | Zustand `machines[id].history` |
| Agent Panel + Alerts | React DOM | Zustand subscription, event-driven | Zustand `agentEvents`, `activeAlert` |

> Old claim: *"Sensor Charts ... throttled 250ms"*. There is no throttle/debounce
> anywhere in `apps/host-twin` (`grep -rn "throttle\|debounce" apps/host-twin` → 0
> matches outside `node_modules`). The backend broadcasts `sensor_update` at a fixed
> 10Hz (`apps/backend-sim/main.py:101`, `asyncio.sleep(0.1)`); the frontend applies each
> one synchronously and replaces `machines[id].history` with a new array reference every
> time (`apps/host-twin/store/factoryStore.ts:241-259`), so `useSensorChart`
> (`apps/host-twin/hooks/useSensorChart.ts:4`) re-renders and ECharts calls `setOption`
> at up to 10Hz, not 4Hz.

**Critical design decision — robot positions [corrected]:**

> Old claim: *"Instead, `useWebSocket` writes position updates directly to a
> `robotPosRef` (`useRef`)... React is never involved in the hot path."*

This is not what the code does today. What's actually true:

1. `robotPosRef.current[id] = {x, y}` is written in the RAF-drain loop
   (`apps/host-twin/hooks/useWebSocket.ts:149`), but that code path is **unreachable** —
   `sensor_update` messages are intercepted in `onmessage` (`useWebSocket.ts:96-112`) and
   applied directly to the Zustand store, so they never reach the queue this drain loop
   reads from.
2. `robotPosRef` is genuinely written once, at robot-mesh spawn time
   (`apps/host-twin/hooks/useThreeScene.ts:322`), and read as a fallback target only when
   a robot has no patrol waypoints (`useThreeScene.ts:354`) — which never happens in
   practice, since every robot gets a hardcoded patrol (`DEFAULT_PATROLS`,
   `useThreeScene.ts:20-24`) assigned the instant it spawns. Live robot movement on
   screen comes from client-side waypoint interpolation, not from network position
   updates.
3. Robot positions from the backend **are written into Zustand**: `applySnapshot`
   merges `snapshot.robots` into `state.robots` on every `sensor_update`
   (`apps/host-twin/store/factoryStore.ts:257`), and `RobotState` includes `x`/`y`
   (`packages/types/src/index.ts:32-37`) — so this is a real position write, not a
   status-only one (see §3.4 correction below).
4. The reason this doesn't cause 10Hz re-renders is that **no component selects
   `state.robots`** anywhere in the app (`grep -rn "\.robots\b" apps/host-twin` finds
   only the write site and unrelated payload variables) — not because the position
   never reaches Zustand.

Accurate one-line version for a whiteboard: *robot position updates are written into
Zustand, but nothing subscribes to that slice, so they cause zero re-renders; the
robots you see moving are driven by a separate client-side patrol animation, not by
those writes.*

### 3.2 Data Flow

**[corrected]** — the diagram showed a single queue that all message types pass
through, with `sensor_update` handled inside `drain()`. The real split happens earlier,
inside `onmessage` itself, and several message types (added later, for the detail
panels and plugin system) were missing.

```
WebSocket message arrives
        │
        ▼
ws.onmessage(e)                                    [useWebSocket.ts:96]
        │
   type === "sensor_update"? ────────────────────────────┐
        │ no                                              │ yes
        ▼                                                 ▼
queueRef.current.push(msg)   ← O(1), never blocks   useFactoryStore.getState()
        │                                              .applySnapshot(p)   ← synchronous,
        ▼                                                 │                  immediate
requestAnimationFrame drain()                             ▼
        │                                          machines{} + robots{} merged into
   queueRef.splice(0), for each msg:                Zustand (see §3.1 correction)
        │
        ├── agent_event      → store.addAgentEvent()
        ├── alert            → store.setActiveAlert()
        ├── robot_dispatch   → store.setDispatchCommand()
        ├── machine_detail   → store.setMachineDetail()
        ├── robot_path       → store.setRobotPath() + updatePathLine()/updateRobotPath()
        ├── component_fault  → store.setComponentFault() + updateComponentFault() (direct mesh update)
        └── plugin_error     → store.addBackendPluginError()
```

### 3.3 Entity Placement System

Users can add machines and robots to the 3D canvas via a modal. The system enforces a limit of **5 entities per type** (press / cnc / conveyor / robot).

**[corrected — addition]** since this section was written, a 5th entity type
(`"custom"`, for user-supplied GLB/GLTF models, §9.1) was added and is **explicitly
exempt** from the 5-per-type cap: `apps/host-twin/hooks/useAddEntityModal.ts:26` —
`if (type !== "custom" && !canAdd(type)) return`. The rest of this section's claims
about the original 4 types are still accurate.

**Flow:**
1. User clicks "+ 추가" in the Palette sidebar → `AddEntityModal` opens
2. Modal shows 4 capped type cards (press / cnc / conveyor / robot) each with a `count / 5` badge, plus an uncapped custom-model row (§9.1)
3. Clicking a card → modal closes → `enterPlacementMode(type, id, label)` in the store
4. User clicks the 3D canvas floor → `placeEntity()` adds the entity to `placedEntities`
5. `useWebSocket` drain loop detects the change and sends `sync_entities` to the backend

**ID generation:** `${type}-${Date.now()}` (e.g., `press-1749375234123`). Default entities retain their legacy IDs (`M1`–`M5`, `R1`–`R3`). **Verified** — `apps/host-twin/hooks/useAddEntityModal.ts:32`.

**Limit enforcement:** `placedEntities.filter(e => e.type === type).length >= 5` — computed at render time, no separate counter state. **Verified** — `MAX_PER_TYPE = 5` at `useAddEntityModal.ts:12`.

**Detail panel routing:** `page.tsx` derives `isMachineSelected` / `isRobotSelected` from `placedEntities.find(e => e.id === selectedId)?.type` — never from ID prefix, so dynamic IDs route correctly. **Verified** — `apps/host-twin/app/page.tsx:67-69`.

### 3.4 Zustand Store

```typescript
interface FactoryStore {
  // Sensor state (from backend)
  machines: Record<string, MachineState>         // includes .history ring buffer
  robots: Record<string, RobotState>             // ← [corrected] includes x/y/heading, not status-only
  agentEvents: AgentEvent[]
  activeAlert: Alert | null
  dispatchCommand: DispatchCommand | null

  // Entity placement (source of truth for canvas layout)
  placedEntities: PlacedEntity[]                 // default: M1–M5 + R1–R3
  placementMode: { type, poolId, label } | null  // non-null while awaiting canvas click
  selectedEntityId: string | null

  // Detail data (streamed at 2Hz when entity selected)
  machineDetails: Record<string, MachineDetail>
  robotPaths: Record<string, RobotPathDetail>
  componentFaults: Record<string, ComponentFaultMap>
}
```

**[corrected]** — old comment on `robots` read `// status only, not position`. `RobotState`
is `{ x, y, heading, status }` (`packages/types/src/index.ts:32-37`) — position included.
This is the field §3.1's correction is about.

> **Note:** this interface sketch predates a large amount of store growth (demo mode,
> dashboard config, computed metrics, rules, work orders, layout config v2, plugin
> panels, backend plugin errors, entity scales, etc. — see
> `apps/host-twin/store/factoryStore.ts` for the current ~30-field shape). Treat this
> block as illustrative of the original sensor/placement/detail slices, not exhaustive.

`MachineState.history` is a `[ts, vibration, temperature, current][]` ring buffer capped at 300 points (30 seconds at 10Hz). **Verified** — `HISTORY_MAX = 300` at `factoryStore.ts:13`, pushed every `applySnapshot` call which fires at the backend's 10Hz tick rate.

### 3.5 Three.js Memory Management

**Geometry and material cache** — every `THREE.BufferGeometry` and `THREE.Material` is created exactly once and stored in a module-level `Map`. All machine and robot meshes share geometry instances via the cache. **Verified** — `apps/host-twin/lib/threeHelpers.ts:5-16`.

```
geoCache: Map<"machine" | "robot", THREE.BufferGeometry>
matCache: Map<"machine_normal" | "machine_degraded" | "machine_fault" | "robot", THREE.Material>
```

**Dispose on unmount** — `disposeScene()` is called in the `useEffect` cleanup:
1. `scene.traverse()` → `geometry.dispose()` + `material.dispose()` on all meshes
2. `renderer.dispose()`

**[corrected — claim removed]** the original third step, `renderer.forceContextLoss()`,
and the accompanying "why" paragraph about WebGL context-limit exhaustion, do not exist
in code. `disposeScene()`'s full body is exactly the two steps above
(`apps/host-twin/lib/threeHelpers.ts:26-35`); `forceContextLoss` does not appear
anywhere in `apps/host-twin` source (only in the `three` package's own `.d.ts` types).
If this protection is still wanted, it needs to be added — right now it isn't there.

### 3.6 File Structure

**[corrected]** — path prefix (`frontend/` → `apps/host-twin/`) and the component/hook
list, which predates most of the plugin system, layout manager, and detail panels.

```
apps/host-twin/
├── app/
│   ├── layout.tsx             # Root layout, Tailwind
│   └── page.tsx               # Layout shell; derives panel routing from entity type (not ID prefix)
├── components/                # FactoryCanvas, Palette, AddEntityModal, MachineDetailPanel,
│                               # RobotDetailPanel, SensorChart, AgentPanel, AlertBanner,
│                               # AlertHistory, ToastContainer, PluginInspectorPanel,
│                               # RuleEditorPanel, LayoutManager, MesReroutingViewer,
│                               # MesOrderBadge, FormulaEditor, BaseECharts, EntityCard,
│                               # DashboardErrorBoundary (21 files total)
├── hooks/                      # useWebSocket, useThreeScene, useSimulator, useConfigSync,
│                               # useRuleEngine, useSensorChart, useAddEntityModal,
│                               # useMachineDetail, useRobotDetail, usePalette (10 files)
├── plugins/                    # bundled example frontend plugins (alertLogPlugin,
│                               # demoControllerPlugin, helloPanelPlugin, sensorChartPlugin,
│                               # sessionRecorderPlugin) — see docs/superpowers/specs, plugin platform
├── store/
│   └── factoryStore.ts        # Zustand store: sensor state + placement + detail + rules + layout + plugins
├── lib/                        # configSerialization, formulaEngine, pluginBootstrap, plugins,
│                               # sdfRecording, threeHelpers, types
├── workers/
│   └── sdfRecordingParser.worker.ts
└── __tests__/                  # 16 vitest files
```

---

## 4. Data Contracts

The WebSocket connection is bidirectional. Messages are JSON with a `type` + `payload` envelope.

**Backend → Frontend:**

**[corrected]** — `plugin_error` (added with the plugin platform) was missing from this union.

```typescript
type WSMessage =
  | { type: "sensor_update";    payload: SensorSnapshot }
  | { type: "robot_dispatch";   payload: DispatchCommand }
  | { type: "agent_event";      payload: AgentEvent }
  | { type: "alert";            payload: Alert }
  | { type: "machine_detail";   payload: MachineDetail }
  | { type: "robot_path";       payload: RobotPathDetail }
  | { type: "component_fault";  payload: ComponentFaultMap }
  | { type: "plugin_error";     payload: PluginErrorEvent }   // ← added
```
(Matches `packages/types/src/index.ts:124-132` exactly.)

**Frontend → Backend:**
```typescript
// Sent on WS connect and whenever placedEntities changes
{ type: "sync_entities"; payload: {
    entities: { id: string; category: "machine" | "robot"; x: number; z: number }[]
}}

// Sent when user selects an entity in the Palette or 3D canvas
{ type: "subscribe_detail";   payload: { entityId: string } }
{ type: "unsubscribe_detail"; payload: { entityId: string } }
```
**Verified** — matches `ws_gateway.py:28-33` and `useWebSocket.ts:7-19`.

### SensorSnapshot
```typescript
{
  ts: number                                    // unix ms
  machines: Record<string, {
    vibration: number                           // Hz
    temperature: number                         // °C
    current: number                             // A
    status: "normal" | "degraded" | "fault" | "offline"   // ← "offline" added
  }>
  robots: Record<string, {
    x: number                                   // 0–20 grid units
    y: number
    heading: number                             // degrees
    status: "idle" | "moving" | "dispatched" | "arrived" | "offline"   // ← [Phase 10] "offline" added
  }>
  srcTs?: Record<string, number>                // ← [Phase 10] per-device last telemetry publish time (unix ms)
}
```
**[corrected — minor]** `MachineStatus` also includes `"offline"` (`packages/types/src/index.ts:19`), not just the 3 values previously listed. **[Phase 10 addition]** `RobotStatus` gained `"offline"` and `SensorSnapshot` gained the optional `srcTs` field (`packages/types/src/index.ts:20,63`) — additive changes only, per the spec's additive-schema rule (§8 of `docs/superpowers/specs/2026-12-06-phase10-mqtt-telemetry-design.md`). Everything else in this block matches `SensorSnapshot`/`RobotState` exactly.

### DispatchCommand
```typescript
{
  robotId: string
  targetMachineId: string
  path: [number, number][]                      // waypoints [[x,y], ...]
  estimatedArrival: number                      // seconds
}
```
**Verified** — matches `packages/types/src/index.ts:46-51`.

### AgentEvent
```typescript
{
  agentId: "A" | "B" | "C"
  status: "running" | "complete" | "error"
  summary: string                               // human-readable Claude output
  ts: number
}
```
**Verified** — matches `packages/types/src/index.ts:39-44`.

---

## 5. Agent Architecture

### 5.1 Agent Design Principles

- Each agent is a **stateless async function**: receives input data + Anthropic client, returns structured output — **Verified**.
- All agents use the same model: `claude-sonnet-4-6` — **Verified**, `agent_a.py:46`, `agent_b.py:62`, `agent_c.py:65`.
- **[corrected]** All agents have a **60-second timeout** with a typed fallback return on failure.
  > Old claim: *"10-second timeout"*. All three agents use `async with asyncio.timeout(60):`
  > (`agent_a.py:43`, `agent_b.py:59`, `agent_c.py:62`) — 60 seconds, not 10. This also
  > invalidates the "exactly our Claude API timeout budget" reasoning in §8's Next.js
  > rationale — see that section's correction.
- Responses are extracted with **regex JSON parsing** — handles Claude wrapping JSON in explanation text — **Verified**, `re.search(r'\{...\}', text, re.DOTALL)` + `json.loads()` in all three `parse_agent_*_response` functions.
- No agent frameworks (LangChain, etc.) — plain Python + `anthropic` SDK — **Verified**, `pyproject.toml` dependencies list only `anthropic`, no agent framework.

### 5.2 Agent A — Diagnostic

**Input:** Machine ID + 30-second sensor history (ts, vibration, temperature, current per tick)
**Output:** `AnomalyReport { severity, classification, affected_components, confidence }`
**Prompt strategy:** Provide compact sensor JSON array, ask for classification in structured JSON. Model is instructed to return only JSON.

**Verified** — matches `agent_a.py:31-40` prompt text and `AnomalyReport` dataclass almost verbatim.

### 5.3 Agent B — Routing

**Input:** Agent A report + current robot positions and statuses
**Output:** `DispatchPlan { robotId, path: [[x,y]...], eta_seconds }`
**Prompt strategy:** Describe the 20×20 grid, list idle robots with coordinates, ask for nearest-robot selection and 3–5 waypoint path.

**Verified** — matches `agent_b.py:32-56` exactly, including the "20x20 units" grid description and "3-5 waypoints" instruction.

**[Phase 10b] Fallback and validation** (`nearest_available_robot`): offline robots are
never considered. The fallback robot is the nearest *idle* robot, or — if none is idle —
the nearest other online robot. The prompt lists only idle robots (or just the fallback
robot when none is idle). The LLM's choice is used only if it parses and names one of the
listed candidates; otherwise (unparseable/hallucinated/unavailable id, API error, 60s
timeout) Agent B returns the fallback with an empty path (straight line) and an ETA of
distance / `ROBOT_SPEED`. With no online robot, it returns an empty `robotId` and the
orchestrator stops the chain.

### 5.4 Agent C — Decision (RICE)

**Input:** Agent A report + Agent B dispatch plan
**Output:** `{ recommendation, rice_scores: { immediate, scheduled, bypass }, rationale }`
**Prompt strategy:** Provide RICE formula definition in prompt. Give fault context and ETA. Ask for three-option comparison with scores and final recommendation.

**Verified** — matches `agent_c.py:39-59` exactly, including the `reach * impact * confidence / effort` formula and the three named options.

### 5.5 Chain Execution

```python
async def _run_chain(machine_id: str):
    report   = await run_agent_a(machine_id, history, client)
    dispatch = await run_agent_b(machine_id, report, robots, client)
    rice     = await run_agent_c(machine_id, report, dispatch, client)
```

**Verified as an illustrative simplification** — actual `orchestrator.py:56-109` also
interleaves `alert`/`agent_event`/`component_fault`/`robot_dispatch` broadcasts between
these three calls (§2.6), which this snippet omits by design (it's showing only the
data dependency chain).

The chain runs as `asyncio.create_task()` — the simulation loop and WebSocket broadcast are never blocked regardless of Claude API latency. **Verified** — `orchestrator.py:27`.

---

## 6. Deployment Architecture

```
Internet
    │
    ├── https://<project>.vercel.app     ← Frontend (Vercel)
    │       Next.js static + SSR
    │       NEXT_PUBLIC_WS_URL → wss://backend
    │
    └── https://<project>.up.railway.app ← Backend (Railway)
            FastAPI + uvicorn
            ANTHROPIC_API_KEY (env var)
            /health ← pinged every 5min by UptimeRobot
```
**Verified** — `vercel.json` and `railway.toml` both present at repo root; `NEXT_PUBLIC_WS_URL` read at `apps/host-twin/hooks/useWebSocket.ts:26`; `ANTHROPIC_API_KEY` read at `apps/backend-sim/agents/orchestrator.py:18`.

### Environment Variables

| Variable | Service | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | Backend | Claude API key — never exposed to frontend |
| `NEXT_PUBLIC_WS_URL` | Frontend | `wss://` URL of Railway backend WebSocket endpoint |

### Keep-Alive Strategy

Railway free tier suspends inactive services after ~10 minutes. UptimeRobot (free plan) pings `GET /health` every 5 minutes.

**[unverifiable from code]** — Railway's exact suspend threshold and whether an
UptimeRobot monitor is actually configured are external-platform/service facts not
present anywhere in this repo (only referenced in this doc and the original planning
docs). Take this paragraph as stated intent, not a verified fact.

**[corrected — response shape]** FastAPI's `/health` handler returns instantly, with
more fields than previously documented:
```json
{"status": "ok", "clients": 2, "pid": 41232, "gateway_id": 139921, "started_at": "2026-08-07 08:00:00"}
```
`pid`/`gateway_id`/`started_at` were added later to detect stale reload workers (see
`apps/backend-sim/main.py:160-169`) — no DB query, no side effects either way.

---

## 7. Performance Characteristics

**[corrected]** — every "Solution" cell in this table needed a correction except the
Three.js cache/dispose row. Re-verified line by line; see §3.1/§3.5 for full detail.

| Concern | Solution | Expected Result |
|---|---|---|
| 10Hz WebSocket → React re-renders | **[corrected]** Not a `robotPosRef` bypass — `sensor_update` skips the RAF queue entirely (handled synchronously in `onmessage`) and *is* written into Zustand `state.robots`. Zero re-renders happen only because no component selects that slice (§3.1). | Zero React re-renders from position updates — **outcome verified true, mechanism was wrong**. Measured 2026-12-26: robot position changes add 0 renders; each `sensor_update` still causes 1 commit from chart history ([measurement](./measurements/react-render-robot-position.md)) |
| ECharts redraw at 10Hz | **[corrected]** No throttle exists in the codebase (`grep` for `throttle`/`debounce` in `apps/host-twin` → 0 matches). Every `sensor_update` triggers `setOption`. | Up to 10 ECharts redraws/sec — **not** 4/sec |
| Three.js GPU memory over 24h | Geometry/material cache + dispose on unmount | Memory stable; no accumulation — **verified** (cache + 2-step dispose confirmed in §3.5; the previously-claimed `forceContextLoss()` step doesn't exist, so treat context-limit protection specifically as unimplemented, not this row's core claim) |
| Claude API latency (3–8s/call) | Non-blocking `asyncio.create_task` + streaming agent status | Sensor stream uninterrupted; UI shows live progress — **mechanism verified** (`orchestrator.py:27`); the "3–8s/call" figure itself is **[unverifiable from code]**, it depends on live Claude API response time, and the configured timeout is actually 60s (§5.1), not tuned to this range |
| WebSocket burst (reconnect) | **[corrected]** The RAF queue only buffers non-`sensor_update` message types (`agent_event`, `alert`, `robot_path`, etc.) — `sensor_update`, the dominant traffic type, is applied synchronously in `onmessage` and never queued. | No message loss for queued types; sensor bursts are absorbed by synchronous store writes instead of a queue |

---

## 8. Key Design Decisions

### Why EventBus over direct function calls?
The simulation loop needs to notify both the WebSocket gateway (fast path) and the agent orchestrator (slow path, may be blocked on Claude API) simultaneously. The EventBus gives each subscriber its own queue, so the slow subscriber never blocks the fast one.

**[corrected — nuance]** in practice today, the "fast path" subscriber (`broadcast_loop`) no longer does any forwarding (§2.2) — `simulation_loop` broadcasts directly. The EventBus's real remaining value is decoupling the orchestrator (the genuinely slow, Claude-API-bound subscriber) from the broadcast path, which is still a correct and useful reason to keep it; the WS-gateway half of the original rationale is now moot.

### Why refs for robot positions instead of Zustand?
**[corrected]** This section previously argued that writing robot positions to Zustand
would cause 30 re-renders/sec, and that a `useRef` avoids this entirely. The current
code doesn't avoid the Zustand write — it does write positions into `state.robots` on
every tick (§3.1) — and still achieves zero re-renders, but for a different reason:
nothing subscribes to that slice. The `useRef` (`robotPosRef`) mechanism this section
describes exists in the code but is not what's preventing the re-renders; see §3.1 for
the accurate mechanism. If the original ref-based design is still wanted, `robotPosRef`
would need to be reconnected in the live message path (`useWebSocket.ts:149` is
currently dead code) and something would need to stop `applySnapshot` from merging
`robots` into the store, or accept the current (also zero-re-render, differently
achieved) behavior as-is.

### Why separate FastAPI backend instead of Next.js API routes?
Next.js Vercel deployment has a 10-second execution limit on serverless functions.
**[corrected]** The original phrase *"which is exactly our Claude API timeout budget"*
no longer holds — the agents' actual configured timeout is 60 seconds (§5.1), well past
Vercel's 10s serverless limit. The rest of the rationale stands independently: a
persistent FastAPI process on Railway has no such limit, can maintain WebSocket
connections indefinitely, and runs the asyncio simulation loop continuously — none of
that depends on the specific timeout number matching.

### Why `claude-sonnet-4-6` over Opus?
Sonnet provides sufficient reasoning quality for structured JSON extraction tasks (fault classification, coordinate routing, RICE scoring) at significantly lower latency and cost. Opus would add latency without meaningful improvement in output quality for these constrained, well-prompted tasks.

**[unverifiable from code]** — this is a subjective quality/cost tradeoff judgment, not something a repo can confirm or refute. The model name itself is verified correct (§5.1).

### Why sync_entities instead of individual add/remove messages?
A full-state sync on every change is simpler to reason about than incremental add/remove: the backend always arrives at the correct state regardless of message ordering or missed events. The payload is small (≤20 entities), so the overhead is negligible. The frontend sends it on WS open (handles reconnect) and whenever `placedEntities` changes (detected in the RAF drain loop via JSON key comparison).

**Verified** — `useWebSocket.ts:123-128` does exactly this JSON-string comparison inside `drain()`.

### Why entity registry in WebSocketGateway instead of ID-prefix convention?
Dynamic entity IDs (`press-1749375234123`, `robot-1749375234456`) have no M/R prefix. Hardcoding prefix checks creates a permanent coupling between ID format and routing logic. The registry is populated by `sync_entities` and provides an explicit `category` lookup.

**[corrected — nuance]** as noted in §2.5, the prefix check (`startswith("M")`/`startswith("R")`) is still present in `get_entity_category()` as an explicit fallback for entities not yet covered by a `sync_entities` call — it wasn't fully removed, just demoted to a fallback.

### Why derive isMachineSelected from placedEntities type instead of ID prefix?
Same reason as entity registry — the frontend must not encode business logic in ID string patterns. `placedEntities.find(e => e.id === selectedId)?.type` is always accurate regardless of how the ID was generated.

**Verified** — `apps/host-twin/app/page.tsx:67-69`.

---

## 9. No-Code Builder Extensions

These extensions let users customize and extend the platform without touching the stable data pipeline or the Three.js render loop.

### 9.1 Custom 3D Model Injection (GLB/GLTF)

A new `EntityType` value `"custom"` carries an optional `modelUrl` on `PlacedEntity`. Users either drag-drop a `.glb`/`.gltf` file (converted to an `ObjectURL`) or paste an external URL in `AddEntityModal`.

```
AddEntityModal (drop / URL) → enterPlacementMode(type, id, label, modelUrl)
        → placeEntity persists { type: "custom", modelUrl }
        → useThreeScene animate loop: loadGLTFModel(modelUrl, id)
```

- **Loader:** `loadGLTFModel()` in `threeHelpers.ts` wraps `GLTFLoader`, auto-scales to a 2-unit bounding box, floor-aligns, and **caches parsed scenes by URL** (clones on reuse). **Verified.**
- **Async race guard:** `gltfLoadingRef` (a `Set<entityId>`) prevents the animate loop from issuing duplicate loads for the same entity while a load is in flight. **Verified.**
- **Gizmo binding:** Custom groups carry `userData.entityId`, so the existing `TransformControls` + grid-snap (`snapToGrid`) path attaches to them unchanged.
- **Memory:** Custom GLTF geometry/materials are **unique per load**, so on entity removal the loop calls `disposeGLTFModel()`. Built-in machines use cached shared geometry and are deliberately **not** disposed on removal. **Verified.**

Storage is browser-memory only (ObjectURL / external URL) — no backend file store. Custom entities receive no MES WorkOrder (the frontend store excludes `type === "custom"` from work-order creation).

**Backend entity-sync mapping (deliberate):** `useWebSocket.buildSyncPayload` maps every non-robot entity — including `custom` — to `category: "machine"` in the `sync_entities` payload. **Verified** — `useWebSocket.ts:13`, `e.type === "robot" ? "robot" : "machine"`.

### 9.2 Draggable Grid Layout Manager (react-grid-layout v2)

`LayoutPanel` moved from CSS-Grid span strings (`col: "1 / 3"`) to **integer coordinates** (`x, y, w, h`). `LayoutConfig.version` is bumped to `2`.

- **Library:** `react-grid-layout@2.x` — a full rewrite. The deprecated `WidthProvider` HOC is **not** used; width comes from the `useContainerWidth()` hook (ResizeObserver-based). Behavior is configured via `dragConfig`/`resizeConfig` objects and `compactor={verticalCompactor}` (not v1 flat props). **Verified** — `apps/host-twin/components/LayoutManager.tsx:7,84,99,141-144`.
- **Persistence:** Drag/resize commits flow through `setLayoutConfig` → serialized into `dashboardConfig` → URL/localStorage (§9.3). Editing is gated by `editingLayout`; panels are `static` when not editing.
- **Migration:** `importConfig` detects `layoutConfig.version !== 2` and resets to the v2 default layout, so legacy share-links degrade gracefully instead of crashing.
- **Edit-mode visual aids:** dashed blue border + tint on the occupied cell, plus a `w×h` grid-size badge in the drag handle, both live-updated and hidden outside edit mode.
- **3D canvas cell-fill:** `FactoryCanvas` uses `h-full` (with a `240px` min-height floor) instead of a fixed `clamp()` height, with its own `ResizeObserver` keeping the WebGL renderer in sync.

### 9.3 Defensive URL Serialization

Custom models + free layout can inflate the config JSON. `lib/configSerialization.ts` guards the URL sync:

```
exportConfig() → lz.compressToEncodedURIComponent → decideSyncStrategy(compressed)
   ├── length ≤ 4000  → write ?config= to URL (history.replaceState)
   └── length > 4000  → saveToLocalStorage("sdf-config-fallback")
                         + delete ?config= + warning Toast
```

**Verified** — `URL_SAFE_LENGTH = 4000` at `apps/host-twin/lib/configSerialization.ts:12`. On load, `applyURLConfig` restores from the URL param first, then falls back to localStorage. The strategy decision is a pure function (`decideSyncStrategy`), fully unit-testable without a DOM.
