"""MQTT topic layout (spec section 5): sdf/{site}/{kind}/{device_id}/{channel}."""
from dataclasses import dataclass

KINDS = ("machine", "robot")
DEVICE_CHANNELS = ("telemetry", "status", "event", "cmd")
BRIDGE_CHANNELS = ("telemetry", "status", "event")
_FORBIDDEN = frozenset("/+#")


class TopicError(ValueError):
    pass


@dataclass(frozen=True)
class DeviceTopic:
    site: str
    kind: str
    device_id: str
    channel: str


def validate_id(device_id: str) -> str:
    if not device_id or any(ch in _FORBIDDEN for ch in device_id):
        raise TopicError(f"device id not usable as a topic level: {device_id!r}")
    return device_id


def device_topic(site: str, kind: str, device_id: str, channel: str) -> str:
    if kind not in KINDS:
        raise TopicError(f"unknown kind: {kind!r}")
    if channel not in DEVICE_CHANNELS:
        raise TopicError(f"unknown channel: {channel!r}")
    return f"sdf/{site}/{kind}/{validate_id(device_id)}/{channel}"


def parse_device_topic(topic: str) -> DeviceTopic:
    parts = topic.split("/")
    if len(parts) != 5 or parts[0] != "sdf":
        raise TopicError(f"not a device topic: {topic!r}")
    _, site, kind, device_id, channel = parts
    if kind not in KINDS or channel not in DEVICE_CHANNELS or not device_id:
        raise TopicError(f"not a device topic: {topic!r}")
    return DeviceTopic(site, kind, device_id, channel)


def entities_topic(site: str) -> str:
    return f"sdf/{site}/fleet/entities"


def chaos_topic(site: str) -> str:
    return f"sdf/{site}/sim/chaos"


def bridge_subscriptions(site: str) -> list[str]:
    return [f"sdf/{site}/+/+/{channel}" for channel in BRIDGE_CHANNELS]
