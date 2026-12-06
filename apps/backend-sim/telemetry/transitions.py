def detect_fault_transitions(
    last_status: dict[str, str], current: dict[str, str]
) -> tuple[list[str], list[str], dict[str, str]]:
    """Return (entered_fault, left_fault, new_last_status).

    - "offline" is a telemetry gap, not a status change: it causes no transition and
      keeps the machine's last known non-offline status (a 1s gap during a fault must
      not clear it nor re-run the agent chain when telemetry resumes).
    - Machines absent from `current` were removed: they are dropped from the returned
      status map, and those last known in fault count as leaving fault.
    """
    entered: list[str] = []
    left: list[str] = []
    new_last: dict[str, str] = {}
    for machine_id, status in current.items():
        before = last_status.get(machine_id)
        if status == "offline":
            if before is not None:
                new_last[machine_id] = before
            continue
        if status == "fault" and before != "fault":
            entered.append(machine_id)
        elif before == "fault" and status != "fault":
            left.append(machine_id)
        new_last[machine_id] = status
    for machine_id, before in last_status.items():
        if machine_id not in current and before == "fault":
            left.append(machine_id)
    return entered, left, new_last
