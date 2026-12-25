import time
from dataclasses import dataclass
from typing import Callable

from simulator.models import MachineState, RobotState
from telemetry.codec import Arrived, DeviceStatus, MachineTelemetry, MissionAccepted, RobotTelemetry, RouteChanged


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

    def on_event(self, kind: str, device_id: str, event: RouteChanged | MissionAccepted | Arrived) -> None:
        dev = self._known(kind, device_id)
        if dev is None:
            return
        if isinstance(event, RouteChanged):
            dev.route = event

    def _is_offline(self, dev: _Device) -> bool:
        if dev.rx_at is None:
            return True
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
            "recommendedPath": [list(p) for p in dev.route.waypoints],
            "targetEntityId": dev.route.targetEntityId,
            "eta": dev.route.eta,
            "pathType": dev.route.pathType,
        }

    def counts(self) -> dict[str, int]:
        """Known devices that have never sent telemetry count as offline, same as stale/reported ones."""
        online = sum(
            1 for dev in self._devices.values()
            if dev.telemetry is not None and not self._is_offline(dev)
        )
        return {"devices_online": online, "devices_offline": len(self._devices) - online}
