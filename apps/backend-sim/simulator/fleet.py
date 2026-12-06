import random

from simulator.devices import MachineDevice, RobotDevice
from telemetry.codec import DispatchCmd, FleetEntity, MachineTelemetry, RobotTelemetry, RouteChanged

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

    def dispatch(self, robot_id: str, cmd: DispatchCmd, now: float) -> bool:
        robot = self._devices.get(robot_id)
        machine = self._devices.get(cmd.targetMachineId)
        if not isinstance(robot, RobotDevice) or not isinstance(machine, MachineDevice):
            print(f"[fleet] dispatch rejected robot={ascii(robot_id)} target={ascii(cmd.targetMachineId)}", flush=True)
            return False
        robot.dispatch(cmd, machine.home, now)
        return True
