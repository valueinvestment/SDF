import asyncio
import json
import math
import re
from dataclasses import dataclass, field
from anthropic import AsyncAnthropic
from agents.agent_a import AnomalyReport
from simulator.devices import ROBOT_SPEED, dispatch_route, route_length
from agents.console import console_safe as _console_safe

@dataclass
class DispatchPlan:
    robotId: str
    path: list[list[float]]
    eta_seconds: float
    reasoning: str = ""
    fallback: bool = False

def _finite_number(v) -> bool:
    # bool is an int subclass; json "true" is never a coordinate
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _valid_path(path) -> list[list[float]] | None:
    """The LLM's path as [[x, y], ...] floats, or None if any point is not two finite numbers."""
    if not isinstance(path, list):
        return None
    points = []
    for point in path:
        if not (isinstance(point, list) and len(point) == 2 and all(_finite_number(v) for v in point)):
            return None
        points.append([float(point[0]), float(point[1])])
    return points


def parse_agent_b_response(text: str, fallback_robot_id: str = "", default_eta: float = 10.0) -> DispatchPlan:
    """Malformed JSON, a non-string robotId or an invalid path -> fallback plan (nearest robot,
    empty path = straight drive). An invalid eta_seconds alone just gets `default_eta`."""
    fallback = DispatchPlan(robotId=fallback_robot_id, path=[], eta_seconds=default_eta, fallback=True)
    match = re.search(r'\{.*\}', text, re.DOTALL)
    if not match:
        return fallback
    try:
        data = json.loads(match.group())
    except json.JSONDecodeError:
        return fallback
    if not isinstance(data, dict) or not isinstance(data.get("robotId"), str):
        return fallback
    path = _valid_path(data.get("path", []))
    if path is None:
        return fallback
    eta = data.get("eta_seconds")
    reasoning = data.get("reasoning", "")
    return DispatchPlan(
        robotId=data["robotId"],
        path=path,
        eta_seconds=float(eta) if _finite_number(eta) and eta >= 0 else default_eta,
        reasoning=reasoning if isinstance(reasoning, str) else "",
    )


def available_robots(robot_states: dict) -> tuple[list[str], bool]:
    """Robots Agent B may dispatch, and whether they are idle ones. Idle robots first; with
    none idle, robots holding at a machine ("arrived"). Never a robot that is moving or
    dispatched (that would silently replace its mission), never an offline one."""
    idle = [rid for rid, s in robot_states.items() if s.get("status") == "idle"]
    if idle:
        return idle, True
    return [rid for rid, s in robot_states.items() if s.get("status") == "arrived"], False


def nearest_available_robot(machine_pos: tuple[float, float], robot_states: dict) -> str | None:
    candidates, _ = available_robots(robot_states)
    if not candidates:
        return None
    mx, my = machine_pos
    return min(candidates, key=lambda rid: math.hypot(robot_states[rid]["x"] - mx, robot_states[rid]["y"] - my))


def route_eta(robot_xy: tuple[float, float], path: list[list[float]], machine_pos: tuple[float, float]) -> float:
    """Seconds for the route the device will actually drive (same rules as RobotDevice.dispatch)."""
    return round(route_length(robot_xy, dispatch_route(path, robot_xy, machine_pos)) / ROBOT_SPEED, 1)


async def run_agent_b(
    machine_id: str,
    machine_pos: tuple[float, float],
    report: AnomalyReport,
    robot_states: dict,
    client: AsyncAnthropic,
) -> DispatchPlan:
    candidate_list, idle = available_robots(robot_states)
    fallback_id = nearest_available_robot(machine_pos, robot_states)
    if fallback_id is None:
        return DispatchPlan(robotId="", path=[], eta_seconds=0.0, reasoning="no available robot", fallback=True)
    candidates = [{"id": rid, "x": robot_states[rid]["x"], "y": robot_states[rid]["y"]} for rid in candidate_list]
    candidate_ids = set(candidate_list)

    def xy(robot_id: str) -> tuple[float, float]:
        return (float(robot_states[robot_id]["x"]), float(robot_states[robot_id]["y"]))

    fallback_eta = route_eta(xy(fallback_id), [], machine_pos)

    def fallback() -> DispatchPlan:
        # Empty path: the robot drives straight to the machine (RobotDevice.dispatch).
        return DispatchPlan(robotId=fallback_id, path=[], eta_seconds=fallback_eta, fallback=True)

    label = "Available idle robots" if idle else "Available robots"
    pick = "Select the nearest idle robot" if idle else "Select the nearest robot"
    prompt = f"""You are a factory floor robot dispatch system.

Factory grid: 20x20 units.
Faulted machine: {machine_id} at position {machine_pos}.
Anomaly: {report.classification} (severity: {report.severity})

{label}:
{json.dumps(candidates, separators=(",", ":"))}

{pick} and compute a direct waypoint path (3-5 waypoints) to the machine.
Return ONLY valid JSON:
{{"robotId": "<id>", "path": [[x,y],...], "eta_seconds": <float>, "reasoning": "<brief>"}}"""

    try:
        async with asyncio.timeout(60):
            print(f"\n[Agent B] REQUEST machine={machine_id}\n{_console_safe(prompt)}\n")
            response = await client.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=256,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = response.content[0].text
            print(f"[Agent B] RESPONSE\n{_console_safe(raw)}\n")
            plan = parse_agent_b_response(raw, fallback_id, default_eta=fallback_eta)
    except Exception:
        return fallback()
    if plan.fallback or plan.robotId not in candidate_ids:
        return fallback()   # unparseable, hallucinated, or not an available robot
    # The device drives robot -> path -> machine at ROBOT_SPEED; report that, not the LLM's guess.
    plan.eta_seconds = route_eta(xy(plan.robotId), plan.path, machine_pos)
    return plan
