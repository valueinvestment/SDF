from simulator.detail_simulator import DetailSimulator


def test_default_machines_present():
    sim = DetailSimulator(seed=42)
    assert all(sim.has_machine(m) for m in ["M1", "M2", "M3", "M4", "M5"])


def test_machine_detail_has_all_parts():
    sim = DetailSimulator(seed=42)
    detail = sim.get_machine_detail("M1")
    assert set(detail["components"].keys()) == {"body", "motor", "actuator", "sensor_unit"}


def test_machine_detail_wear_in_range():
    sim = DetailSimulator(seed=42)
    detail = sim.get_machine_detail("M2")
    for part, data in detail["components"].items():
        assert 0 <= data["wear"] <= 100


def test_thermal_grid_shape():
    sim = DetailSimulator(seed=42)
    detail = sim.get_machine_detail("M3")
    assert len(detail["thermalGrid"]) == 4
    assert all(len(row) == 4 for row in detail["thermalGrid"])


def test_inject_fault_raises_wear():
    sim = DetailSimulator(seed=42)
    sim.inject_component_fault("M1", "motor")
    detail = sim.get_machine_detail("M1")
    assert detail["components"]["motor"]["status"] in ("warn", "critical")


def test_sync_machines_adds_and_removes():
    sim = DetailSimulator(seed=42)
    sim.sync_machines(["M1", "M9"])
    assert sim.has_machine("M9") and not sim.has_machine("M2")
