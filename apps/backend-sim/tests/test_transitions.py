from telemetry.transitions import detect_fault_transitions


def test_detects_entering_and_leaving_fault():
    previous = {"M1": "normal", "M2": "fault", "M3": "fault"}
    current = {"M1": "fault", "M2": "normal", "M3": "fault", "M4": "fault"}
    entered, left, last = detect_fault_transitions(previous, current)
    assert sorted(entered) == ["M1", "M4"]
    assert left == ["M2"]
    assert last == current


def test_offline_causes_no_transition_and_keeps_last_known_status():
    # A telemetry gap during a fault must not clear it, nor re-run the chain on recovery.
    entered, left, last = detect_fault_transitions({"M1": "fault"}, {"M1": "offline"})
    assert (entered, left, last) == ([], [], {"M1": "fault"})
    entered, left, last = detect_fault_transitions(last, {"M1": "fault"})
    assert (entered, left, last) == ([], [], {"M1": "fault"})


def test_offline_from_normal_then_fault_enters_once():
    entered, left, last = detect_fault_transitions({"M1": "normal"}, {"M1": "offline"})
    assert (entered, left, last) == ([], [], {"M1": "normal"})
    entered, left, last = detect_fault_transitions(last, {"M1": "fault"})
    assert (entered, left) == (["M1"], [])


def test_never_seen_offline_machine_is_not_recorded():
    assert detect_fault_transitions({}, {"M1": "offline"}) == ([], [], {})


def test_removed_machines_are_dropped_and_faulted_ones_leave_fault():
    entered, left, last = detect_fault_transitions({"M1": "fault", "M2": "normal", "M3": "normal"}, {"M3": "normal"})
    assert entered == [] and left == ["M1"]
    assert last == {"M3": "normal"}


def test_inputs_are_not_mutated():
    previous = {"M1": "fault"}
    detect_fault_transitions(previous, {})
    assert previous == {"M1": "fault"}
