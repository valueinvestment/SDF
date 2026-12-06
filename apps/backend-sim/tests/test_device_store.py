import typing

from telemetry.codec import Arrived, DeviceStatus, MachineTelemetry, MissionAccepted, RobotTelemetry, RouteChanged
from telemetry.store import DeviceStateStore, _Device


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def machine(ts=1, status="normal"):
    return MachineTelemetry(ts=ts, seq=1, vibration=40, temperature=60, current=10, status=status)


def robot(ts=1, x=1.0, y=2.0, status="idle"):
    return RobotTelemetry(ts=ts, seq=1, x=x, y=y, heading=0, status=status)


def make(stale=1.0):
    clock = Clock()
    store = DeviceStateStore(stale_sec=stale, clock=clock)
    store.set_known_devices({"M1": "machine", "R1": "robot"})
    return store, clock


def test_unknown_device_is_ignored_and_counted():                      # rule 1
    store, _ = make()
    store.on_telemetry("machine", "M9", machine())
    store.on_telemetry("robot", "M1", robot())  # known id, wrong kind
    assert store.machine_states() == {}
    assert store.unknown_device_msgs == 2


def test_known_but_never_heard_is_omitted():                           # rule 2
    store, _ = make()
    assert store.machine_states() == {}
    assert store.robots_snapshot() == {}


def test_reported_status_passes_through():                             # rule 5
    store, _ = make()
    store.on_telemetry("machine", "M1", machine(status="fault"))
    assert store.machine_states()["M1"].status == "fault"


def test_offline_status_after_telemetry_marks_offline():               # rule 3
    store, _ = make()
    store.on_telemetry("robot", "R1", robot(x=3, y=4))
    store.on_status("robot", "R1", DeviceStatus(state="offline", ts=2, reason="lwt"))
    r = store.robots_snapshot()["R1"]
    assert (r.status, r.x, r.y) == ("offline", 3, 4)  # frozen at last pose


def test_stale_telemetry_marks_offline():                              # rule 4
    store, clock = make(stale=1.0)
    store.on_telemetry("machine", "M1", machine())
    clock.now += 1.0
    assert store.machine_states()["M1"].status == "normal"  # boundary: not yet stale
    clock.now += 0.01
    assert store.machine_states()["M1"].status == "offline"


def test_fresh_telemetry_recovers_but_online_status_alone_does_not():
    store, clock = make()
    store.on_telemetry("robot", "R1", robot())
    store.on_status("robot", "R1", DeviceStatus(state="offline", ts=2, reason="lwt"))
    store.on_status("robot", "R1", DeviceStatus(state="online", ts=3, reason="connect"))
    assert store.robots_snapshot()["R1"].status == "offline"
    store.on_telemetry("robot", "R1", robot(ts=4))
    assert store.robots_snapshot()["R1"].status == "idle"


def test_cleared_status_is_ignored():
    store, _ = make()
    store.on_telemetry("robot", "R1", robot())
    store.on_status("robot", "R1", None)
    assert store.robots_snapshot()["R1"].status == "idle"


def test_online_status_does_not_revive_a_device_gone_stale():
    store, clock = make(stale=1.0)
    store.on_telemetry("robot", "R1", robot())
    clock.now += 2.0  # now stale
    assert store.robots_snapshot()["R1"].status == "offline"
    store.on_status("robot", "R1", DeviceStatus(state="online", ts=3, reason="connect"))
    assert store.robots_snapshot()["R1"].status == "offline"


def test_set_known_devices_same_id_different_kind_resets_state():
    store, _ = make()
    store.on_telemetry("machine", "M1", machine())
    assert "M1" in store.machine_states()
    store.set_known_devices({"M1": "robot", "R1": "robot"})
    assert store.machine_states() == {}
    assert store.robots_snapshot() == {}  # M1 is now a known robot but hasn't sent telemetry yet
    store.on_telemetry("robot", "M1", robot())
    assert "M1" in store.robots_snapshot()


def test_staleness_uses_receive_time_not_device_ts():
    store, clock = make(stale=1.0)
    store.on_telemetry("machine", "M1", machine(ts=0))
    assert store.machine_states()["M1"].status == "normal"
    clock.now += 0.5
    assert store.machine_states()["M1"].status == "normal"


def test_removing_a_device_drops_its_state_and_keeps_others():
    store, _ = make()
    store.on_telemetry("machine", "M1", machine())
    store.on_telemetry("robot", "R1", robot())
    store.set_known_devices({"R1": "robot"})
    assert store.machine_states() == {}
    assert "R1" in store.robots_snapshot()
    assert store.machine_ids == []


def test_counts_treats_never_heard_known_device_as_offline():
    store, _ = make()
    store.on_telemetry("machine", "M1", machine())
    # R1 is known (see `make`) but has never sent telemetry.
    assert store.counts() == {"devices_online": 1, "devices_offline": 1}


def test_src_ts_and_counts():
    store, clock = make()
    store.on_telemetry("machine", "M1", machine(ts=11))
    store.on_telemetry("robot", "R1", robot(ts=22))
    assert store.src_ts() == {"M1": 11, "R1": 22}
    assert store.counts() == {"devices_online": 2, "devices_offline": 0}
    clock.now += 5
    assert store.counts() == {"devices_online": 0, "devices_offline": 2}


def test_on_event_is_annotated_with_device_event_union():
    hints = typing.get_type_hints(DeviceStateStore.on_event)
    assert hints["event"] == typing.Union[RouteChanged, MissionAccepted, Arrived]


def test_is_offline_treats_never_received_as_offline():
    store, _ = make()
    dev = _Device(kind="machine", telemetry=None, rx_at=None)
    assert store._is_offline(dev) is True


def test_robot_path_detail_from_route():
    store, _ = make()
    assert store.robot_path_detail("R1") is None
    store.on_telemetry("robot", "R1", robot(x=5, y=6))
    store.on_event("robot", "R1", RouteChanged(ts=1, pathType="idle_patrol", waypoints=[[5, 6], [9, 6]]))
    assert store.robot_path_detail("R1") == {
        "robotId": "R1",
        "currentPos": [5.0, 6.0],
        "recommendedPath": [[5.0, 6.0], [9.0, 6.0]],
        "targetEntityId": None,
        "eta": 0.0,
        "pathType": "idle_patrol",
    }
    assert store.robot_path_detail("M1") is None


def test_robot_path_detail_waypoints_are_a_copy():
    store, _ = make()
    store.on_telemetry("robot", "R1", robot(x=5, y=6))
    store.on_event("robot", "R1", RouteChanged(ts=1, pathType="idle_patrol", waypoints=[[5, 6], [9, 6]]))
    first = store.robot_path_detail("R1")
    first["recommendedPath"][0][0] = 999.0
    first["recommendedPath"].append([1, 1])
    second = store.robot_path_detail("R1")
    assert second["recommendedPath"] == [[5.0, 6.0], [9.0, 6.0]]
