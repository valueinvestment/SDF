def detect_fault_transitions(previous: dict[str, str], current: dict[str, str]) -> tuple[list[str], list[str]]:
    """Return (entered_fault, left_fault) for machines present in `current`."""
    entered: list[str] = []
    left: list[str] = []
    for machine_id, status in current.items():
        before = previous.get(machine_id)
        if status == "fault" and before != "fault":
            entered.append(machine_id)
        elif before == "fault" and status != "fault":
            left.append(machine_id)
    return entered, left
