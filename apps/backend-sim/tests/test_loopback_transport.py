import pytest
from simulator.fleet import DEFAULT_ENTITIES
from telemetry.codec import DispatchCmd, FleetEntity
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
    assert h["invalid_msgs"] == 0 and h["unknown_device_msgs"] == 0


def test_health_reports_unknown_device_msgs_from_store():
    store = DeviceStateStore()
    t = LoopbackTransport(store, seed=1)
    store.on_status("machine", "GHOST", None)
    assert store.unknown_device_msgs == 1
    assert t.health()["unknown_device_msgs"] == 1


class FlakyStore(DeviceStateStore):
    def __init__(self):
        super().__init__()
        self.raised = False

    def on_telemetry(self, kind, device_id, telemetry):
        if not self.raised:
            self.raised = True
            raise RuntimeError("boom")
        super().on_telemetry(kind, device_id, telemetry)


@pytest.mark.asyncio
async def test_run_loop_survives_a_failing_tick():
    import asyncio
    store = FlakyStore()
    t = LoopbackTransport(store, seed=1, hz=100.0)
    await t.publish_entities(DEFAULT_ENTITIES)
    await t.start()
    await asyncio.sleep(0.1)
    assert store.raised
    assert not t._task.done()         # the loop is still alive after the failing tick
    await t.stop()
    assert store.machine_states()     # later ticks still reached the store


@pytest.mark.asyncio
async def test_start_is_idempotent_while_running():
    t = LoopbackTransport(DeviceStateStore(), seed=1, hz=100.0)
    await t.start()
    first = t._task
    await t.start()
    assert t._task is first
    await t.stop()
    await t.start()                   # restart after stop gets a fresh task
    assert t._task is not None and t._task is not first
    await t.stop()


def test_factory_defaults_to_loopback_and_rejects_unknown():
    assert isinstance(build_transport({}, DeviceStateStore()), LoopbackTransport)
    with pytest.raises(ValueError):
        build_transport({"TELEMETRY_TRANSPORT": "carrier-pigeon"}, DeviceStateStore())


@pytest.mark.asyncio
async def test_loopback_dispatch_reaches_the_robot():
    store = DeviceStateStore()
    t = LoopbackTransport(store, seed=1, clock=lambda: 0.0)
    await t.publish_entities(DEFAULT_ENTITIES)
    cmd = DispatchCmd(missionId="m-1", targetMachineId="M1", path=[], issuedAt=0)
    assert await t.send_dispatch("R2", cmd) is True
    t.step(now=0.1, dt=0.1)
    assert store.robots_snapshot()["R2"].status == "dispatched"
    assert store.robot_path_detail("R2")["pathType"] == "dispatch"
    assert await t.send_dispatch("M1", cmd) is False
