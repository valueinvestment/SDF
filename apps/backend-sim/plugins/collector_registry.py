import asyncio
import time
from dataclasses import dataclass
from simulator.models import MachineState
from plugins.contracts import Collector
from plugins.errors import PluginErrorEntry


@dataclass
class _CacheEntry:
    state: MachineState
    last_success: float
    poll_interval_sec: float


class CollectorRegistry:
    def __init__(self):
        self._collectors: dict[str, Collector] = {}
        # (collector_id, machine_id) conflicts already reported, so each is logged once.
        self._reported_conflicts: set[tuple[str, str]] = set()
        self._cache: dict[str, _CacheEntry] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._errors: dict[str, list[PluginErrorEntry]] = {}

    def _claims_of_others(self, collector_id: str) -> dict[str, str]:
        """machine_id -> collector_id for every other registered collector, read from
        their *current* machine_ids (some collectors, e.g. DeviceStoreCollector, are live)."""
        claims: dict[str, str] = {}
        for cid, c in self._collectors.items():
            if cid != collector_id:
                for mid in c.machine_ids:
                    claims.setdefault(mid, cid)
        return claims

    def register(self, collector: Collector) -> None:
        if collector.id in self._collectors:
            raise ValueError(f"[CollectorRegistry] collector id already registered: {collector.id}")
        claims = self._claims_of_others(collector.id)
        for mid in collector.machine_ids:
            if mid in claims:
                raise ValueError(
                    f"[CollectorRegistry] machine '{mid}' already owned by collector '{claims[mid]}'"
                )
        self._collectors[collector.id] = collector

    async def poll_once(self, collector_id: str) -> None:
        collector = self._collectors[collector_id]
        try:
            states = await collector.collect()
        except Exception as e:
            print(f"[CollectorRegistry] collector '{collector.id}' collect() failed: {ascii(str(e))}", flush=True)
            self.record_error(collector.id, str(e))
            return
        now = time.time()
        owned = set(collector.machine_ids)
        claims = self._claims_of_others(collector.id)
        for mid, state in states.items():
            if mid not in owned:
                continue  # not this collector's machine: never let it overwrite another's cache
            other = claims.get(mid)
            if other is not None:
                self._report_conflict(collector.id, mid, other)
                continue
            self._reported_conflicts.discard((collector.id, mid))
            self._cache[mid] = _CacheEntry(
                state=state, last_success=now, poll_interval_sec=collector.poll_interval_sec
            )

    def _report_conflict(self, collector_id: str, machine_id: str, other_id: str) -> None:
        if (collector_id, machine_id) in self._reported_conflicts:
            return
        self._reported_conflicts.add((collector_id, machine_id))
        message = (
            f"machine {ascii(machine_id)} is also claimed by collector {ascii(other_id)}; "
            f"ignoring its state from {ascii(collector_id)}"
        )
        print(f"[CollectorRegistry] {message}", flush=True)
        self.record_error(collector_id, message)

    async def prime_all(self) -> None:
        for cid in list(self._collectors):
            await self.poll_once(cid)

    def start_all(self) -> None:
        for cid, collector in self._collectors.items():
            if cid not in self._tasks:
                self._tasks[cid] = asyncio.create_task(self._run_loop(collector))

    async def _run_loop(self, collector: Collector) -> None:
        while True:
            await asyncio.sleep(collector.poll_interval_sec)
            await self.poll_once(collector.id)

    def stop_all(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        self._tasks.clear()

    def get_cached_state(self, machine_id: str) -> MachineState | None:
        entry = self._cache.get(machine_id)
        if entry is None:
            return None
        if time.time() - entry.last_success > 3 * entry.poll_interval_sec:
            return entry.state.model_copy(update={"status": "offline"})
        return entry.state

    def record_error(self, plugin_id: str, message: str) -> None:
        self._errors.setdefault(plugin_id, []).append(PluginErrorEntry(message=message, ts=time.time()))

    def get_all_errors(self) -> dict[str, list[PluginErrorEntry]]:
        return {k: list(v) for k, v in self._errors.items()}
