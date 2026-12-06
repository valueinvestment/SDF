import asyncio
import time
import os
import uuid
from anthropic import AsyncAnthropic
from gateway.event_bus import EventBus
from gateway.ws_gateway import WebSocketGateway
from telemetry.codec import DispatchCmd
from telemetry.snapshot import LatestSnapshot
from telemetry.transport import Transport
from agents.agent_a import run_agent_a
from agents.agent_b import run_agent_b
from agents.agent_c import run_agent_c

class AgentOrchestrator:
    def __init__(self, bus: EventBus, gateway: WebSocketGateway, latest: LatestSnapshot, detail_sim=None,
                 transport: Transport | None = None):
        self._bus = bus
        self._transport = transport
        self._gateway = gateway
        self._latest = latest
        self._detail_sim = detail_sim
        self._client = AsyncAnthropic(api_key=os.environ.get("ANTHROPIC_API_KEY", ""))
        self._running = False

    async def start(self):
        q = self._bus.subscribe()
        self._running = True
        while self._running:
            event = await q.get()
            if event["type"] == "anomaly_detected":
                asyncio.create_task(self._run_chain(event["machineId"]))

    async def _emit(self, agent_id: str, status: str, summary: str = ""):
        await self._gateway.broadcast({
            "type": "agent_event",
            "payload": {
                "agentId": agent_id,
                "status": status,
                "summary": summary,
                "ts": int(time.time() * 1000),
            }
        })

    def _map_components_to_parts(self, components: list[str], severity: str) -> dict:
        COMPONENT_PART_MAP = {
            "bearing": "motor",    "spindle": "motor",     "motor_surge": "motor",
            "hydraulic": "actuator", "press_head": "actuator", "belt": "actuator",
            "sensor": "sensor_unit",
            "temperature": "body", "overheating": "body",
        }
        result = {}
        for c in components:
            part = COMPONENT_PART_MAP.get(c.lower(), "body")
            result[part] = {
                "severity": "critical" if severity == "high" else "warn",
                "description": c,
            }
        return result

    async def _run_chain(self, machine_id: str):
        await self._gateway.broadcast({
            "type": "alert",
            "payload": {"machineId": machine_id, "ts": int(time.time() * 1000)},
        })

        await self._emit("A", "running")
        snapshot = self._latest.get()
        if snapshot is None or machine_id not in snapshot.machines:
            await self._emit("A", "error", "Machine no longer exists")
            return
        machine = snapshot.machines[machine_id]
        history = [
            {"ts": snapshot.ts, "vibration": machine.vibration,
             "temperature": machine.temperature, "current": machine.current}
        ]
        report = await run_agent_a(machine_id, history, self._client)
        await self._emit("A", "complete" if not report.fallback else "error",
                         f"{report.classification} ({report.severity} severity, {report.confidence:.0%} confidence)")

        if not report.fallback and report.affected_components:
            faulted_parts = self._map_components_to_parts(report.affected_components, report.severity)
            await self._gateway.broadcast({
                "type": "component_fault",
                "payload": {
                    "machineId": machine_id,
                    "faultedParts": faulted_parts,
                }
            })
            if self._detail_sim:
                for part in faulted_parts:
                    self._detail_sim.inject_component_fault(machine_id, part)

        await self._emit("B", "running")
        machine_pos = self._gateway.get_entity_position(machine_id)
        if machine_pos is None:
            await self._emit("B", "error", "Machine position unknown")
            return
        # Agent A's LLM call can take a long time: dispatch against the robots as they are now.
        robot_snapshot = self._latest.get() or snapshot
        robot_states = {rid: {"x": r.x, "y": r.y, "status": r.status}
                        for rid, r in robot_snapshot.robots.items()}
        dispatch = await run_agent_b(machine_id, machine_pos, report, robot_states, self._client)
        if not dispatch.robotId:
            await self._emit("B", "error", "No available robot")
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
                # False covers broker down, bad id and a PUBACK timeout (the robot may still have
                # it); the transport logs which, so the UI only claims what is known.
                await self._emit("B", "error", f"Dispatch to {dispatch.robotId} unconfirmed (see backend log)")

        await self._emit("C", "running")
        rice = await run_agent_c(machine_id, report, dispatch, self._client)
        await self._emit("C", "complete" if not rice.get("fallback") else "error",
                         f"Recommendation: {rice['recommendation']}. {rice.get('rationale','')[:120]}")
