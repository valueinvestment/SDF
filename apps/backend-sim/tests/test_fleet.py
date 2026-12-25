from simulator.fleet import DEFAULT_ENTITIES, Fleet
from telemetry.codec import DispatchCmd, FleetEntity, RouteChanged


def ent(id, kind, x=0.0, z=0.0):
    return FleetEntity(id=id, kind=kind, x=x, z=z)


def test_default_entities_match_previous_layout():
    assert [(e.id, e.kind, e.x, e.z) for e in DEFAULT_ENTITIES] == [
        ("M1", "machine", 3.0, 3.0), ("M2", "machine", 7.0, 3.0), ("M3", "machine", 12.0, 3.0),
        ("M4", "machine", 3.0, 12.0), ("M5", "machine", 12.0, 12.0),
        ("R1", "robot", 10.0, 10.0), ("R2", "robot", 5.0, 5.0), ("R3", "robot", 15.0, 5.0),
    ]


def test_reconcile_add_remove_and_kind_change():
    f = Fleet(seed=1, now=0.0)
    added, removed = f.reconcile([ent("M1", "machine"), ent("X", "robot")], now=0.0)
    assert sorted(added) == ["M1", "X"] and removed == []
    added, removed = f.reconcile([ent("X", "machine")], now=1.0)
    assert sorted(removed) == ["M1", "X"]   # X changed kind -> removed and re-added
    assert added == ["X"]
    assert f.devices["X"].kind == "machine"


def test_reconcile_moves_existing_devices_without_recreating():
    f = Fleet(seed=1, now=0.0)
    f.reconcile([ent("R9", "robot", 0, 0), ent("M1", "machine", 1, 1)], now=0.0)
    robot = f.devices["R9"]
    added, removed = f.reconcile([ent("R9", "robot", 8, 8), ent("M1", "machine", 2, 2)], now=1.0)
    assert added == [] and removed == []
    assert f.devices["R9"] is robot and (robot.x, robot.y) == (8.0, 8.0)
    assert f.devices["M1"].home == (2.0, 2.0)


def test_tick_returns_one_telemetry_per_device():
    f = Fleet(seed=1, now=0.0)
    f.reconcile(DEFAULT_ENTITIES, now=0.0)
    out = f.tick(now=0.1, dt=0.1)
    assert sorted(did for _, did, _ in out) == ["M1", "M2", "M3", "M4", "M5", "R1", "R2", "R3"]


def test_drain_events_yields_robot_routes():
    f = Fleet(seed=1, now=0.0)
    f.reconcile(DEFAULT_ENTITIES, now=0.0)
    events = f.drain_events()
    assert sorted(did for _, did, _ in events) == ["R1", "R2", "R3"]
    assert all(isinstance(ev, RouteChanged) for _, _, ev in events)
    assert f.route_event("R1", now=5.0).ts == 5000
    assert f.route_event("M1", now=5.0) is None


def test_fault_scheduler_one_machine_at_a_time():
    f = Fleet(seed=1, now=0.0, fault_interval=(10.0, 10.0), fault_duration=5.0)
    f.reconcile([ent("M1", "machine"), ent("M2", "machine")], now=0.0)

    def faulted(now):
        return [did for _, did, t in f.tick(now=now, dt=0.1) if t.status == "fault"]

    assert faulted(9.9) == []
    first = faulted(10.0)
    assert len(first) == 1
    assert faulted(14.9) == first
    assert faulted(15.0) == []        # cleared; next fault scheduled 10s later
    assert faulted(24.9) == []
    assert len(faulted(25.0)) == 1


def test_removed_faulted_machine_releases_scheduler():
    f = Fleet(seed=1, now=0.0, fault_interval=(1.0, 1.0), fault_duration=100.0)
    f.reconcile([ent("M1", "machine")], now=0.0)
    f.tick(now=1.0, dt=0.1)
    f.reconcile([ent("M2", "machine")], now=2.0)
    f.tick(now=2.0, dt=0.1)            # notices M1 is gone, schedules next at 3.0
    out = f.tick(now=3.0, dt=0.1)
    assert [t.status for _, _, t in out] == ["fault"]


def test_dispatch_resolves_target_machine_position():
    f = Fleet(seed=1, now=0.0)
    f.reconcile([ent("R9", "robot", 0, 0), ent("M1", "machine", 0, 3)], now=0.0)
    f.drain_events()
    cmd = DispatchCmd(missionId="m-1", targetMachineId="M1", path=[], issuedAt=0)
    assert f.dispatch("R9", cmd, now=1.0) is True
    _, _, accepted = f.drain_events()[0]
    assert accepted.type == "mission_accepted"
    assert f.devices["R9"]._waypoints[-1] == (0.0, 3.0)


def test_dispatch_rejects_unknown_robot_or_machine():
    f = Fleet(seed=1, now=0.0)
    f.reconcile([ent("R9", "robot"), ent("M1", "machine")], now=0.0)
    bad_target = DispatchCmd(missionId="m-1", targetMachineId="NOPE", path=[], issuedAt=0)
    good = DispatchCmd(missionId="m-2", targetMachineId="M1", path=[], issuedAt=0)
    assert f.dispatch("R9", bad_target, now=0.0) is False
    assert f.dispatch("M1", good, now=0.0) is False      # a machine is not a robot
    assert f.dispatch("R404", good, now=0.0) is False
