"""MQTT topic layout (spec section 5): sdf/{site}/{kind}/{device_id}/{channel}."""
from dataclasses import dataclass

KINDS = ("machine", "robot")
DEVICE_CHANNELS = ("telemetry", "status", "event", "cmd")
BRIDGE_CHANNELS = ("telemetry", "status", "event")
_FORBIDDEN = frozenset("/+#\0")


class TopicError(ValueError):
    pass


@dataclass(frozen=True)
class DeviceTopic:
    site: str
    kind: str
    device_id: str
    channel: str


def _validate_topic_level(level: str, label: str) -> str:
    if not level or any(ch in _FORBIDDEN for ch in level):
        raise TopicError(f"{label} not usable as a topic level: {level!r}")
    return level


def validate_id(device_id: str) -> str:
    return _validate_topic_level(device_id, "device id")


def validate_site(site: str) -> str:
    """For startup config checks: names the env var so a bad value fails with a clear error."""
    try:
        return _validate_topic_level(site, "site")
    except TopicError as e:
        raise TopicError(f"invalid SDF_SITE: {e}") from None


def device_topic(site: str, kind: str, device_id: str, channel: str) -> str:
    _validate_topic_level(site, "site")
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
    _validate_topic_level(site, "site")
    return f"sdf/{site}/fleet/entities"


def chaos_topic(site: str) -> str:
    _validate_topic_level(site, "site")
    return f"sdf/{site}/sim/chaos"


def bridge_subscriptions(site: str) -> list[str]:
    _validate_topic_level(site, "site")
    return [f"sdf/{site}/+/+/{channel}" for channel in BRIDGE_CHANNELS]
