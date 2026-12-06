import random
import pytest
from simulator.devices import ARRIVED_HOLD_SEC, ROBOT_SPEED, MachineDevice, RobotDevice, patrol_route
from telemetry.codec import Arrived, DispatchCmd, MissionAccepted, RouteChanged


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


def cmd(mission="m-1", path=None, target="M1"):
    return DispatchCmd(missionId=mission, targetMachineId=target,
                       path=[[2.0, 0.0]] if path is None else path, issuedAt=0)


def fresh_robot():
    r = RobotDevice("R9", (0.0, 0.0), now=0.0)
    r.drain_events()
    return r


def test_dispatch_emits_acceptance_and_dispatch_route():
    r = fresh_robot()
    r.dispatch(cmd(), target_xy=(2.0, 0.0), now=1.0)
    accepted, route = r.drain_events()
    assert isinstance(accepted, MissionAccepted) and accepted.missionId == "m-1"
    assert (route.pathType, route.targetEntityId, route.waypoints) == ("dispatch", "M1", [[2.0, 0.0]])
    assert route.eta == pytest.approx(2.0 / ROBOT_SPEED)


def test_dispatched_is_reported_once_then_robot_drives():
    r = fresh_robot()
    r.dispatch(cmd(), target_xy=(2.0, 0.0), now=1.0)
    t = r.tick(now=1.1, dt=1.0)
    assert (t.status, t.x) == ("dispatched", 0.0)
    t = r.tick(now=2.1, dt=1.0)
    assert (t.status, t.x) == ("moving", 0.5)


def test_arrival_holds_then_resumes_patrol():
    r = fresh_robot()
    r.dispatch(cmd(), target_xy=(2.0, 0.0), now=0.0)
    r.drain_events()
    r.tick(now=0.0, dt=1.0)                      # dispatched
    for i in range(1, 5):                        # 4 x 0.5 = 2.0 units
        t = r.tick(now=float(i), dt=1.0)
    assert (t.status, t.x) == ("arrived", 2.0)
    (arrived,) = r.drain_events()
    assert isinstance(arrived, Arrived) and arrived.missionId == "m-1"
    t = r.tick(now=4.0 + ARRIVED_HOLD_SEC - 0.1, dt=1.0)
    assert (t.status, t.x) == ("arrived", 2.0)   # holds position
    t = r.tick(now=4.0 + ARRIVED_HOLD_SEC, dt=1.0)
    assert t.status == "idle"
    (route,) = r.drain_events()
    assert route.pathType == "idle_patrol"


def test_empty_path_drives_straight_to_the_target():
    r = fresh_robot()
    r.tick(now=0.5, dt=1.0)                       # move a bit along the patrol first: (0.5, 0)
    r.drain_events()
    r.dispatch(cmd(path=[]), target_xy=(0.5, 3.0), now=1.0)
    _, route = r.drain_events()
    assert route.waypoints == [[0.5, 0.0], [0.5, 3.0]]


def test_duplicate_mission_is_ignored_and_new_mission_replaces():
    r = fresh_robot()
    r.dispatch(cmd("m-1"), target_xy=(2.0, 0.0), now=0.0)
    r.drain_events()
    r.dispatch(cmd("m-1"), target_xy=(2.0, 0.0), now=0.5)   # QoS1 redelivery
    assert r.drain_events() == []
    r.dispatch(cmd("m-2", path=[[0.0, 4.0]], target="M2"), target_xy=(0.0, 4.0), now=1.0)
    accepted, route = r.drain_events()
    assert accepted.missionId == "m-2" and route.targetEntityId == "M2"


def test_path_not_ending_at_machine_gets_the_machine_appended():
    r = fresh_robot()
    r.dispatch(cmd(path=[[1.0, 0.0]]), target_xy=(1.0, 2.0), now=0.0)
    _, route = r.drain_events()
    assert route.waypoints == [[1.0, 0.0], [1.0, 2.0]]
    assert route.eta == pytest.approx(3.0 / ROBOT_SPEED)


def test_path_already_ending_at_machine_is_kept_as_is():
    r = fresh_robot()
    r.dispatch(cmd(path=[[1.0, 0.0], [1.0, 2.0 + 1e-9]]), target_xy=(1.0, 2.0), now=0.0)
    _, route = r.drain_events()
    assert route.waypoints == [[1.0, 0.0], [1.0, 2.0 + 1e-9]]


def test_robot_with_partial_llm_path_ends_at_the_machine():
    r = fresh_robot()
    r.dispatch(cmd(path=[[1.0, 0.0]]), target_xy=(1.0, 1.0), now=0.0)
    for i in range(1, 6):
        t = r.tick(now=float(i), dt=1.0)
    assert (t.status, t.x, t.y) == ("arrived", 1.0, 1.0)


def test_finished_mission_redelivered_after_patrol_is_ignored():
    r = fresh_robot()
    r.dispatch(cmd("m-1"), target_xy=(2.0, 0.0), now=0.0)
    for i in range(0, 6):
        r.tick(now=float(i), dt=1.0)
    r.tick(now=100.0, dt=1.0)                    # hold over -> back on patrol
    assert r.status == "idle"
    r.drain_events()
    r.dispatch(cmd("m-1"), target_xy=(2.0, 0.0), now=101.0)
    assert r.drain_events() == [] and r.status == "idle"


def test_older_mission_cannot_replace_a_newer_one():
    r = fresh_robot()
    r.dispatch(cmd("m-a"), target_xy=(2.0, 0.0), now=0.0)
    r.dispatch(cmd("m-b", target="M2"), target_xy=(2.0, 0.0), now=0.1)
    r.drain_events()
    r.dispatch(cmd("m-a"), target_xy=(2.0, 0.0), now=0.2)   # late redelivery of A
    assert r.drain_events() == []
    assert r.route_event(now=0.3).targetEntityId == "M2"


def test_mission_memory_is_bounded():
    r = fresh_robot()
    for i in range(40):
        r.dispatch(cmd(f"m-{i}"), target_xy=(2.0, 0.0), now=float(i))
    r.drain_events()
    r.dispatch(cmd("m-0"), target_xy=(2.0, 0.0), now=50.0)   # evicted -> accepted again
    accepted, _ = r.drain_events()
    assert accepted.missionId == "m-0"
