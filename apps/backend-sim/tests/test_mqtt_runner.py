import asyncio
import time

import pytest
from simulator.fleet import DEFAULT_ENTITIES, Fleet
from simulator.mqtt_runner import SimulatorRunner, supervise
from telemetry.codec import ChaosCommand, DispatchCmd, FleetEntities, FleetEntity, encode


class FakeLink:
    def __init__(self, kind, device_id, on_connected, on_command):
        self.kind, self.device_id = kind, device_id
        self.on_connected, self.on_command = on_connected, on_command
        self.is_up = False
        self.calls: list[str] = []
        self.published: list[tuple[str, object, int]] = []

    def start(self):
        self.calls.append("start")
        self.is_up = True

    async def stop(self, clear: bool = False):
        self.calls.append(f"stop(clear={clear})")
        self.is_up = False

    async def crash(self):
        self.calls.append("crash")
        self.is_up = False

    def publish(self, channel, model, qos):   # non-blocking enqueue, like DeviceLink
        self.published.append((channel, model, qos))
        return True


def make(chaos=True):
    links: dict[str, FakeLink] = {}

    def factory(kind, device_id, on_connected, on_command):
        link = FakeLink(kind, device_id, on_connected, on_command)
        links[device_id] = link
        return link

    runner = SimulatorRunner(site="local", fleet=Fleet(seed=1, now=0.0), link_factory=factory,
                             clock=lambda: 0.0, chaos_enabled=chaos)
    return runner, links


def entities(*ents):
    return encode(FleetEntities(ts=1, entities=list(ents)))


@pytest.mark.asyncio
async def test_entities_start_and_stop_links():
    runner, links = make()
    await runner.on_entities(encode(FleetEntities(ts=1, entities=DEFAULT_ENTITIES)))
    assert sorted(links) == ["M1", "M2", "M3", "M4", "M5", "R1", "R2", "R3"]
    assert all(l.calls == ["start"] for l in links.values())
    await runner.on_entities(entities(FleetEntity(id="R1", kind="robot", x=10, z=10)))
    assert links["M1"].calls == ["start", "stop(clear=True)"]
    assert links["R1"].calls == ["start"]


@pytest.mark.asyncio
async def test_bad_entities_payload_is_ignored():
    runner, links = make()
    await runner.on_entities(b"{nope")
    assert links == {}


@pytest.mark.asyncio
async def test_entities_with_unusable_ids_are_skipped():
    runner, links = make()
    await runner.on_entities(entities(FleetEntity(id="a/b", kind="robot", x=0, z=0),
                                      FleetEntity(id="R1", kind="robot", x=10, z=10)))
    assert sorted(links) == ["R1"]


@pytest.mark.asyncio
async def test_tick_publishes_telemetry_only_for_up_links_and_events_qos1():
    runner, links = make()
    await runner.on_entities(entities(FleetEntity(id="M1", kind="machine", x=0, z=0),
                                      FleetEntity(id="R1", kind="robot", x=10, z=10)))
    links["M1"].is_up = False
    await runner.tick_once(now=0.1, dt=0.1)
    assert links["M1"].published == []
    channels = [(c, q) for c, _, q in links["R1"].published]
    assert ("telemetry", 0) in channels and ("event", 1) in channels


@pytest.mark.asyncio
async def test_on_connected_republishes_robot_route():
    runner, links = make()
    await runner.on_entities(entities(FleetEntity(id="R1", kind="robot", x=10, z=10)))
    await runner.on_link_connected(links["R1"])
    channel, model, qos = links["R1"].published[-1]
    assert (channel, qos, model.type) == ("event", 1, "route_changed")


@pytest.mark.asyncio
async def test_chaos_crash_and_revive():
    runner, links = make(chaos=True)
    await runner.on_entities(entities(FleetEntity(id="R1", kind="robot", x=10, z=10)))
    await runner.on_chaos(encode(ChaosCommand(deviceId="R1", action="crash")))
    await runner.on_chaos(encode(ChaosCommand(deviceId="R1", action="revive")))
    await runner.on_chaos(encode(ChaosCommand(deviceId="nope", action="crash")))
    assert links["R1"].calls == ["start", "crash", "start"]


@pytest.mark.asyncio
async def test_chaos_ignored_when_disabled():
    runner, links = make(chaos=False)
    await runner.on_entities(entities(FleetEntity(id="R1", kind="robot", x=10, z=10)))
    await runner.on_chaos(encode(ChaosCommand(deviceId="R1", action="crash")))
    assert links["R1"].calls == ["start"]


@pytest.mark.asyncio
async def test_shutdown_stops_every_link_without_clearing():
    runner, links = make()
    await runner.on_entities(entities(FleetEntity(id="M1", kind="machine", x=0, z=0)))
    await runner.shutdown()
    assert links["M1"].calls == ["start", "stop(clear=False)"]


@pytest.mark.asyncio
async def test_shutdown_stops_links_concurrently():
    runner, links = make()
    await runner.on_entities(encode(FleetEntities(ts=1, entities=DEFAULT_ENTITIES)))

    for link in links.values():
        async def slow_stop(clear=False, link=link):
            await asyncio.sleep(0.2)
            link.calls.append(f"stop(clear={clear})")
        link.stop = slow_stop
    t0 = time.monotonic()
    await runner.shutdown()
    assert time.monotonic() - t0 < 0.5   # 8 links x 0.2s would be 1.6s sequentially
    assert all(l.calls[-1] == "stop(clear=False)" for l in links.values())


class RecordingRunner:
    def __init__(self, order):
        self.order = order

    async def shutdown(self):
        self.order.append("shutdown")


@pytest.mark.asyncio
async def test_supervise_exits_nonzero_when_a_task_dies(capsys):
    order: list[str] = []

    async def control():
        try:
            await asyncio.Event().wait()
        finally:
            order.append("control cancelled")

    async def ticks():
        raise RuntimeError("tick bug")

    code = await supervise(asyncio.create_task(control()), asyncio.create_task(ticks()),
                           asyncio.Event(), RecordingRunner(order))
    assert code == 1
    assert order == ["control cancelled", "shutdown"]   # control is gone before links stop
    assert "tick bug" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_supervise_clean_stop_exits_zero():
    order: list[str] = []
    stop = asyncio.Event()

    async def forever():
        await asyncio.Event().wait()

    stop.set()
    code = await supervise(asyncio.create_task(forever()), asyncio.create_task(forever()), stop, RecordingRunner(order))
    assert code == 0 and order == ["shutdown"]


@pytest.mark.asyncio
async def test_only_robot_links_get_a_command_handler():
    runner, links = make()
    await runner.on_entities(entities(FleetEntity(id="M1", kind="machine", x=0, z=3),
                                      FleetEntity(id="R1", kind="robot", x=10, z=10)))
    assert links["M1"].on_command is None
    assert links["R1"].on_command is not None


@pytest.mark.asyncio
async def test_command_dispatches_the_robot_and_bad_payloads_are_ignored():
    runner, links = make()
    await runner.on_entities(entities(FleetEntity(id="M1", kind="machine", x=0, z=3),
                                      FleetEntity(id="R1", kind="robot", x=10, z=10)))
    await runner.tick_once(now=0.1, dt=0.1)          # flush creation events
    r1 = links["R1"]
    await r1.on_command(r1, b"{garbage")
    cmd = DispatchCmd(missionId="m-1", targetMachineId="M1", path=[], issuedAt=0)
    await r1.on_command(r1, encode(cmd))
    await runner.tick_once(now=0.2, dt=0.1)
    events = [m for c, m, _ in r1.published if c == "event"]
    assert [e.type for e in events][-2:] == ["mission_accepted", "route_changed"]
