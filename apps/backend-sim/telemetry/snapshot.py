from simulator.models import SensorSnapshot


class LatestSnapshot:
    """The snapshot most recently broadcast to clients. Agents analyse exactly what the
    operator saw instead of drawing a fresh random sample."""

    def __init__(self) -> None:
        self._snapshot: SensorSnapshot | None = None

    def set(self, snapshot: SensorSnapshot) -> None:
        self._snapshot = snapshot

    def get(self) -> SensorSnapshot | None:
        return self._snapshot
