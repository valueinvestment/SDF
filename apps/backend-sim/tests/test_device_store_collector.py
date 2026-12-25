import pytest
from plugins.contracts import Collector
from telemetry.codec import MachineTelemetry
from telemetry.collector import DeviceStoreCollector
from telemetry.store import DeviceStateStore


@pytest.mark.asyncio
async def test_collects_machine_states_from_store_and_tracks_live_ids():
    store = DeviceStateStore()
    c = DeviceStoreCollector(store)
    assert isinstance(c, Collector)
    assert c.machine_ids == []
    store.set_known_devices({"M1": "machine", "R1": "robot"})
    assert c.machine_ids == ["M1"]
    store.on_telemetry("machine", "M1", MachineTelemetry(ts=1, seq=1, vibration=1, temperature=2, current=3, status="fault"))
    states = await c.collect()
    assert states["M1"].status == "fault"
