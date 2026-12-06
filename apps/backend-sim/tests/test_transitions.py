from telemetry.transitions import detect_fault_transitions


def test_detects_entering_and_leaving_fault():
    previous = {"M1": "normal", "M2": "fault", "M3": "fault"}
    current = {"M1": "fault", "M2": "normal", "M3": "fault", "M4": "fault"}
    entered, left = detect_fault_transitions(previous, current)
    assert sorted(entered) == ["M1", "M4"]
    assert left == ["M2"]


def test_fault_to_offline_counts_as_leaving():
    assert detect_fault_transitions({"M1": "fault"}, {"M1": "offline"}) == ([], ["M1"])
