from simulator.models import MachineState
from telemetry.store import DeviceStateStore


class DeviceStoreCollector:
    """Feeds DeviceStateStore into CollectorRegistry so PipelineStages and anomaly
    detection work unchanged. machine_ids is live: entity sync adds/removes machines."""

    def __init__(self, store: DeviceStateStore, id: str = "devices", poll_interval_sec: float = 0.1):
        self.id = id
        self.poll_interval_sec = poll_interval_sec
        self._store = store

    @property
    def machine_ids(self) -> list[str]:
        return self._store.machine_ids

    async def collect(self) -> dict[str, MachineState]:
        return self._store.machine_states()
