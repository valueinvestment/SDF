import pytest
from simulator.fleet import DEFAULT_ENTITIES
from telemetry.codec import FleetEntity
from telemetry.factory import build_transport
from telemetry.store import DeviceStateStore
from telemetry.transport import LoopbackTransport, Transport


@pytest.mark.asyncio
async def test_entities_and_ticks_flow_into_the_store():
    store = DeviceStateStore()
    t = LoopbackTransport(store, seed=1, clock=lambda: 1000.0)
    await t.publish_entities(DEFAULT_ENTITIES)
    t.step(now=1000.1, dt=0.1)
    assert set(store.machine_states()) == {"M1", "M2", "M3", "M4", "M5"}
    assert set(store.robots_snapshot()) == {"R1", "R2", "R3"}
    assert store.robot_path_detail("R2")["pathType"] == "idle_patrol"   # route event delivered


@pytest.mark.asyncio
async def test_removed_entities_disappear():
    store = DeviceStateStore()
    t = LoopbackTransport(store, seed=1, clock=lambda: 0.0)
    await t.publish_entities(DEFAULT_ENTITIES)
    await t.publish_entities([FleetEntity(id="R1", kind="robot", x=10, z=10)])
    t.step(now=0.1, dt=0.1)
    assert store.machine_states() == {} and set(store.robots_snapshot()) == {"R1"}


@pytest.mark.asyncio
async def test_start_stop_runs_and_cancels_background_task():
    store = DeviceStateStore()
    t = LoopbackTransport(store, seed=1, hz=100.0)
    await t.publish_entities(DEFAULT_ENTITIES)
    await t.start()
    import asyncio
    await asyncio.sleep(0.05)
    await t.stop()
    assert store.machine_states()


def test_health_and_protocol():
    t = LoopbackTransport(DeviceStateStore(), seed=1)
    assert isinstance(t, Transport)
    h = t.health()
    assert h["transport"] == "loopback" and h["broker"] == "n/a" and h["reconnects"] == 0


def test_factory_defaults_to_loopback_and_rejects_unknown():
    assert isinstance(build_transport({}, DeviceStateStore()), LoopbackTransport)
    with pytest.raises(ValueError):
        build_transport({"TELEMETRY_TRANSPORT": "carrier-pigeon"}, DeviceStateStore())
