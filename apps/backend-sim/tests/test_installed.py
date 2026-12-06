from plugins.installed import build_installed_collectors, installed_pipeline_stages
from telemetry.collector import DeviceStoreCollector
from telemetry.store import DeviceStateStore


def test_build_installed_collectors_registers_the_device_store_collector():
    store = DeviceStateStore()
    store.set_known_devices({"M1": "machine"})
    collectors = build_installed_collectors(store)
    assert [type(c) for c in collectors] == [DeviceStoreCollector]
    assert collectors[0].machine_ids == ["M1"]


def test_installed_pipeline_stages_starts_empty():
    assert installed_pipeline_stages == []
