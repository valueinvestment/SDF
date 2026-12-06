import asyncio
import json
import math
import re
from dataclasses import dataclass, field
from anthropic import AsyncAnthropic
from agents.agent_a import AnomalyReport
from simulator.devices import ROBOT_SPEED

@dataclass
class DispatchPlan:
    robotId: str
    path: list[list[float]]
    eta_seconds: float
    reasoning: str = ""
    fallback: bool = False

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


async def run_agent_b(
    machine_id: str,
    machine_pos: tuple[float, float],
    report: AnomalyReport,
    robot_states: dict,
    client: AsyncAnthropic,
) -> DispatchPlan:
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
                              robot_states[fallback_id]["y"] - machine_pos[1]) / ROBOT_SPEED

    def fallback() -> DispatchPlan:
        # Empty path: the robot drives straight to the machine (RobotDevice.dispatch).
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
