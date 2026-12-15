import asyncio
import time
from contextlib import suppress
from typing import Callable, Protocol, runtime_checkable

from simulator.fleet import Fleet
from telemetry.codec import DispatchCmd, FleetEntity
from telemetry.store import DeviceStateStore


@runtime_checkable
class Transport(Protocol):
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def publish_entities(self, entities: list[FleetEntity]) -> None: ...
    async def send_dispatch(self, robot_id: str, cmd: DispatchCmd) -> bool: ...
    def health(self) -> dict: ...


class LoopbackTransport:
    """Runs the device Fleet inside the api process and feeds DeviceStateStore directly,
    through the same store API MqttTransport uses -- no broker needed (pytest, Railway,
    plain local runs)."""

    def __init__(self, store: DeviceStateStore, seed: int | None = None, hz: float = 10.0,
                 clock: Callable[[], float] = time.time):
        self._store = store
        self._clock = clock
        self._period = 1.0 / hz
        self._fleet = Fleet(seed=int(time.time()) if seed is None else seed, now=clock())
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return  # already running -- a second loop would double-tick the fleet
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def publish_entities(self, entities: list[FleetEntity]) -> None:
        self._store.set_known_devices({e.id: e.kind for e in entities})
        self._fleet.reconcile(entities, self._clock())

    async def send_dispatch(self, robot_id: str, cmd: DispatchCmd) -> bool:
        return self._fleet.dispatch(robot_id, cmd, self._clock())

    def step(self, now: float, dt: float) -> None:
        for kind, device_id, telemetry in self._fleet.tick(now, dt):
            self._store.on_telemetry(kind, device_id, telemetry)
        for kind, device_id, event in self._fleet.drain_events():
            self._store.on_event(kind, device_id, event)

    async def _run(self) -> None:
        last = self._clock()
        while True:
            await asyncio.sleep(self._period)
            now = self._clock()
            try:
                self.step(now, now - last)
            except Exception as e:
                # One bad tick must not kill the device loop for the life of the process.
                print(f"[loopback] tick failed: {ascii(repr(e))}", flush=True)
            last = now

    def health(self) -> dict:
        return {
            "transport": "loopback", "broker": "n/a", "reconnects": 0,
            "invalid_msgs": 0,  # nothing is decoded in-process; key kept for parity with MQTT
            "handler_errors": 0,
            "crashes": 0,
            "unknown_device_msgs": self._store.unknown_device_msgs,
            **self._store.counts(),
        }
