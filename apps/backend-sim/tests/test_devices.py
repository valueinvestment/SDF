import random
import pytest
from simulator.devices import MachineDevice, RobotDevice, patrol_route
from telemetry.codec import RouteChanged


def test_machine_normal_ranges_and_seq():
    m = MachineDevice("M1", (3.0, 3.0), random.Random(1))
    for i in range(1, 6):
        t = m.tick(now=1000.0 + i, dt=0.1)
        assert t.seq == i
        assert t.status == "normal"
        assert 20 <= t.vibration <= 80 and 40 <= t.temperature <= 90 and 5 <= t.current <= 30
    assert t.ts == int((1000.0 + 5) * 1000)


def test_machine_fault_window():
    m = MachineDevice("M1", (3.0, 3.0), random.Random(1))
    m.start_fault(now=10.0, duration=30.0)
    t = m.tick(now=20.0, dt=0.1)
    assert t.status == "fault" and 120 <= t.vibration <= 200
    assert m.is_faulted(39.9)
    assert not m.is_faulted(40.0)
    assert m.tick(now=40.0, dt=0.1).status == "normal"


def test_patrol_route_rules():
    assert patrol_route("R2", (5.0, 5.0)) == [(5, 5), (9, 5), (9, 9), (5, 9), (5, 5)]   # default robot at default home
    assert patrol_route("R2", (1.0, 1.0)) == [(1, 1), (5, 1), (5, 5), (1, 5)]          # moved default robot -> square
    assert patrol_route("R9", (2.0, 3.0)) == [(2, 3), (6, 3), (6, 7), (2, 7)]          # custom robot -> square


def test_robot_emits_route_on_creation():
    r = RobotDevice("R2", (5.0, 5.0), now=0.0)
    events = r.drain_events()
    assert len(events) == 1 and isinstance(events[0], RouteChanged)
    assert events[0].pathType == "idle_patrol"
    assert events[0].waypoints == [[5, 5], [9, 5], [9, 9], [5, 9], [5, 5]]
    assert r.drain_events() == []


def test_robot_patrols_at_half_unit_per_second():
    r = RobotDevice("R2", (5.0, 5.0), now=0.0)
    t = None
    for i in range(1, 9):
        t = r.tick(now=float(i), dt=1.0)
    assert (t.x, t.y, t.heading, t.status) == (9.0, 5.0, 0.0, "idle")
    t = r.tick(now=9.0, dt=1.0)
    assert (t.x, t.y, t.heading) == (9.0, 5.5, 90.0)


def test_robot_patrol_loops():
    r = RobotDevice("R2", (5.0, 5.0), now=0.0)
    for i in range(1, 34):          # perimeter 16 units = 32s, then 1s more
        t = r.tick(now=float(i), dt=1.0)
    assert (t.x, t.y) == (5.5, 5.0)


def test_long_tick_wraps_whole_laps_instead_of_stopping_short():
    r = RobotDevice("R2", (5.0, 5.0), now=0.0)
    t = r.tick(now=40.0, dt=40.0)   # 20 units on a 16-unit lap -> 4 units along
    assert (t.x, t.y) == (9.0, 5.0)


def test_degenerate_route_does_not_spin_forever():
    r = RobotDevice("R9", (0.0, 0.0), now=0.0)
    r._waypoints = [(0.0, 0.0), (0.0, 0.0)]   # all points identical
    r._index = 0
    t = r.tick(now=1.0, dt=1.0)
    assert (t.x, t.y) == (0.0, 0.0)


def test_set_home_relocates_and_restarts_patrol():
    r = RobotDevice("R9", (0.0, 0.0), now=0.0)
    r.drain_events()
    r.tick(now=1.0, dt=1.0)
    r.set_home((10.0, 10.0), now=2.0)
    assert (r.x, r.y) == (10.0, 10.0)
    (ev,) = r.drain_events()
    assert ev.waypoints[0] == [10, 10]
    r.set_home((10.0, 10.0), now=3.0)   # unchanged home -> no new route
    assert r.drain_events() == []


def test_route_event_can_be_regenerated_for_reconnects():
    r = RobotDevice("R2", (5.0, 5.0), now=0.0)
    first = r.drain_events()[0]
    again = r.route_event(now=7.0)
    assert again.waypoints == first.waypoints and again.ts == 7000
