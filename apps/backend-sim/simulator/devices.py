"""Transport-agnostic simulated devices. Time is always injected (`now` = unix seconds,
`dt` = seconds since the previous tick) so behaviour is deterministic under test."""
import math
import random
from collections import deque

from telemetry.codec import Arrived, DispatchCmd, MachineTelemetry, MissionAccepted, RobotTelemetry, RouteChanged

ROBOT_SPEED = 0.5  # units/s -- same as the frontend's former client-side patrol speed
ARRIVED_HOLD_SEC = 10.0  # robot waits at the machine before resuming patrol
MISSION_MEMORY = 32      # accepted missionIds remembered for idempotency (spec section 11)
_SAME_POINT_EPS = 1e-6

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


def dispatch_route(path: list[list[float]], start: tuple[float, float],
                   target: tuple[float, float]) -> list[tuple[float, float]]:
    """Waypoints a dispatched robot follows: the given path, always ending at the target
    machine; an empty path is a straight drive from `start`."""
    route = [(float(x), float(y)) for x, y in path] or [start]
    lx, ly = route[-1]
    if math.hypot(target[0] - lx, target[1] - ly) > _SAME_POINT_EPS:
        route.append((float(target[0]), float(target[1])))
    return route


def route_length(start: tuple[float, float], waypoints: list[tuple[float, float]]) -> float:
    total, (px, py) = 0.0, start
    for x, y in waypoints:
        total += math.hypot(x - px, y - py)
        px, py = x, y
    return total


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
        self._mission_id: str | None = None
        # Not cleared on patrol: a late redelivery of a finished or replaced mission must not restart it.
        self._accepted_missions: deque[str] = deque(maxlen=MISSION_MEMORY)
        self._arrived_until: float | None = None
        self._start_patrol(now)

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
        if cmd.missionId in self._accepted_missions:
            return  # QoS 1 may redeliver; missionId makes acceptance idempotent
        self._accepted_missions.append(cmd.missionId)
        self._waypoints = dispatch_route(cmd.path, (self.x, self.y), target_xy)
        self._index = 0
        self._path_type = "dispatch"
        self._target = cmd.targetMachineId
        self._mission_id = cmd.missionId
        self._arrived_until = None
        self.status = "dispatched"
        self._events.append(MissionAccepted(ts=_ms(now), missionId=cmd.missionId))
        self._events.append(self.route_event(now))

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
        return route_length((self.x, self.y), self._waypoints[self._index:])

    def _perimeter(self) -> float:
        wps = self._waypoints
        return sum(math.hypot(wps[(i + 1) % len(wps)][0] - x, wps[(i + 1) % len(wps)][1] - y)
                   for i, (x, y) in enumerate(wps))

    def _advance(self, step: float, now: float) -> None:
        # A patrol is a closed loop the robot is always on, so whole laps are a no-op:
        # dropping them keeps step < one lap, which the bounded loop below always covers.
        if self._path_type == "idle_patrol" and self._waypoints:
            perimeter = self._perimeter()
            if perimeter > 0:
                step %= perimeter
        # Bounded loop: a route whose points coincide must not spin forever. A dispatch
        # route is not a loop, so no modulo there: len+1 iterations reach its end (arrival).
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
