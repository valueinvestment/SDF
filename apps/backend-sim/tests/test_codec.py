import pytest
from simulator.models import RobotState, SensorSnapshot
from telemetry.codec import (
    Arrived, ChaosCommand, DeviceStatus, DispatchCmd, FleetEntities, FleetEntity,
    MachineTelemetry, MissionAccepted, RobotTelemetry, RouteChanged,
    decode, decode_event, decode_status, decode_telemetry, encode,
)


def test_machine_telemetry_round_trip():
    t = MachineTelemetry(ts=1, seq=2, vibration=40.0, temperature=60.0, current=10.0, status="normal")
    assert decode_telemetry("machine", encode(t)) == t


def test_robot_telemetry_round_trip():
    t = RobotTelemetry(ts=1, seq=2, x=1.5, y=2.5, heading=90.0, status="idle")
    assert decode_telemetry("robot", encode(t)) == t


def test_device_never_reports_offline_itself():
    raw = b'{"ts":1,"seq":1,"x":0,"y":0,"heading":0,"status":"offline"}'
    with pytest.raises(ValueError):
        decode_telemetry("robot", raw)


def test_decode_telemetry_rejects_unknown_kind():
    with pytest.raises(ValueError):
        decode_telemetry("drone", b'{"ts":1,"seq":1,"x":0,"y":0,"heading":0,"status":"idle"}')


def test_missing_field_rejected():
    with pytest.raises(ValueError):
        decode_telemetry("machine", b'{"ts":1,"seq":1}')


def test_invalid_json_rejected():
    with pytest.raises(ValueError):
        decode_telemetry("machine", b"not json")


def test_status_round_trip_and_empty_payload_means_cleared():
    s = DeviceStatus(state="offline", ts=5, reason="lwt")
    assert decode_status(encode(s)) == s
    assert decode_status(b"") is None


@pytest.mark.parametrize("event", [
    RouteChanged(ts=1, pathType="idle_patrol", waypoints=[[0, 0], [4, 0]]),
    MissionAccepted(ts=1, missionId="m-1"),
    Arrived(ts=1, missionId="m-1"),
])
def test_events_decode_by_discriminator(event):
    assert decode_event(encode(event)) == event


def test_unknown_event_type_rejected():
    with pytest.raises(ValueError):
        decode_event(b'{"type":"selfie","ts":1}')


def test_control_payloads_round_trip():
    ents = FleetEntities(ts=1, entities=[FleetEntity(id="M1", kind="machine", x=1, z=2)])
    assert decode(FleetEntities, encode(ents)) == ents
    cmd = DispatchCmd(missionId="m-1", targetMachineId="M1", path=[[0, 0]], issuedAt=3)
    assert decode(DispatchCmd, encode(cmd)) == cmd
    chaos = ChaosCommand(deviceId="R1", action="crash")
    assert decode(ChaosCommand, encode(chaos)) == chaos


def test_snapshot_accepts_offline_robot_and_src_ts():
    snap = SensorSnapshot(
        ts=1, machines={},
        robots={"R1": RobotState(x=0, y=0, heading=0, status="offline")},
        srcTs={"R1": 123},
    )
    assert snap.model_dump()["srcTs"] == {"R1": 123}


def test_snapshot_src_ts_defaults_to_empty():
    assert SensorSnapshot(ts=1, machines={}, robots={}).srcTs == {}


@pytest.mark.parametrize("path", [[[1.0]], [[1.0, 2.0, 3.0]], [[float("nan"), 1.0]], [[1.0, float("inf")]]])
def test_dispatch_cmd_rejects_points_that_are_not_two_finite_numbers(path):
    with pytest.raises(ValueError):
        DispatchCmd(missionId="m-1", targetMachineId="M1", path=path, issuedAt=0)


def test_dispatch_cmd_decode_rejects_three_number_points():
    raw = b'{"type":"dispatch","missionId":"m-1","targetMachineId":"M1","path":[[1,2,3]],"issuedAt":0}'
    with pytest.raises(ValueError):
        decode(DispatchCmd, raw)
