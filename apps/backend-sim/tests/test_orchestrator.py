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


@pytest.mark.asyncio
async def test_agent_b_sees_robots_from_snapshot_taken_after_agent_a(monkeypatch):
    seen = {}
    latest = LatestSnapshot()
    latest.set(snapshot())

    async def fake_a(machine_id, history, client):
        # world moves on while the LLM call runs
        latest.set(SensorSnapshot(ts=9, machines={}, robots={"R3": RobotState(x=7, y=7, heading=0, status="idle")}))
        return AnomalyReport(severity="high", classification="x", affected_components=[], confidence=0.9)

    async def fake_b(machine_id, machine_pos, report, robot_states, client):
        seen["robots"] = robot_states
        return DispatchPlan(robotId="R3", path=[[7, 7]], eta_seconds=1.0)

    async def fake_c(machine_id, report, dispatch, client):
        return {"recommendation": "immediate_repair", "rationale": "", "fallback": False}

    monkeypatch.setattr(orch_mod, "run_agent_a", fake_a)
    monkeypatch.setattr(orch_mod, "run_agent_b", fake_b)
    monkeypatch.setattr(orch_mod, "run_agent_c", fake_c)
    await AgentOrchestrator(EventBus(), FakeGateway({"M1": (3.0, 4.0)}), latest)._run_chain("M1")
    assert list(seen["robots"]) == ["R3"]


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
    errors = [m["payload"]["summary"] for m in gw.sent if m["type"] == "agent_event"
              and m["payload"]["agentId"] == "B" and m["payload"]["status"] == "error"]
    assert errors == ["Dispatch to R2 unconfirmed (see backend log)"]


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
    errors = [m["payload"]["summary"] for m in gw.sent if m["type"] == "agent_event"
              and m["payload"]["agentId"] == "B" and m["payload"]["status"] == "error"]
    assert errors == ["No available robot"]


@pytest.mark.asyncio
async def test_robot_dispatch_and_summary_use_the_plan_eta(monkeypatch):
    patch_agents(monkeypatch)
    latest = LatestSnapshot()
    latest.set(snapshot())
    gw = FakeGateway({"M1": (3.0, 4.0)})
    await AgentOrchestrator(EventBus(), gw, latest)._run_chain("M1")
    (rd,) = [m["payload"] for m in gw.sent if m["type"] == "robot_dispatch"]
    assert rd["estimatedArrival"] == 1.0
    summaries = [m["payload"]["summary"] for m in gw.sent if m["type"] == "agent_event"
                 and m["payload"]["agentId"] == "B" and m["payload"]["status"] == "complete"]
    assert summaries == ["Dispatching R2 → M1 (ETA 1s)"]
