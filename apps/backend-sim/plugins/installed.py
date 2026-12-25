"""Static plugin registration -- the only file a plugin author needs to edit to
add a Collector or PipelineStage. dynamic_loader.py's importlib-based loader
calls CollectorRegistry.register()/PipelineRegistry.register() at the same
entry points used here, without changing this file's shape."""
from plugins.contracts import Collector, PipelineStage
from telemetry.collector import DeviceStoreCollector
from telemetry.store import DeviceStateStore


def build_installed_collectors(store: DeviceStateStore) -> list[Collector]:
    return [
        DeviceStoreCollector(store=store),
    ]


installed_pipeline_stages: list[PipelineStage] = []
