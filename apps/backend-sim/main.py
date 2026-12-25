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
orchestrator = AgentOrchestrator(bus, gateway, latest_snapshot, detail_sim, transport)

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
    global _last_status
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

            entered, left, _last_status = detect_fault_transitions(
                _last_status, {mid: s.status for mid, s in machines.items()}
            )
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
    await asyncio.gather(*tasks, return_exceptions=True)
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
