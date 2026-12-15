from typing import Mapping

from telemetry.store import DeviceStateStore
from telemetry.transport import LoopbackTransport, Transport


def build_transport(env: Mapping[str, str], store: DeviceStateStore) -> Transport:
    kind = env.get("TELEMETRY_TRANSPORT", "loopback")
    if kind == "loopback":
        return LoopbackTransport(store)
    if kind == "mqtt":
        from telemetry.mqtt_transport import MqttTransport  # lazy: loopback never imports aiomqtt
        return MqttTransport(
            store,
            site=env.get("SDF_SITE", "local"),
            host=env.get("MQTT_HOST", "localhost"),
            port=int(env.get("MQTT_PORT", "1883")),
            keepalive=int(env.get("SDF_BRIDGE_KEEPALIVE", "15")),
        )
    raise ValueError(f"unknown TELEMETRY_TRANSPORT: {kind!r} (expected 'loopback' or 'mqtt')")
