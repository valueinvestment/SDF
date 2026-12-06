import pytest
from telemetry.topics import (
    DeviceTopic, TopicError, bridge_subscriptions, chaos_topic, device_topic,
    entities_topic, parse_device_topic, validate_id,
)


def test_device_topic_round_trip():
    topic = device_topic("local", "robot", "R1", "telemetry")
    assert topic == "sdf/local/robot/R1/telemetry"
    assert parse_device_topic(topic) == DeviceTopic("local", "robot", "R1", "telemetry")


@pytest.mark.parametrize("topic", [
    "sdf/local/robot/R1",                # too few levels
    "sdf/local/robot/R1/telemetry/x",    # too many levels
    "xyz/local/robot/R1/telemetry",      # wrong root
    "sdf/local/drone/R1/telemetry",      # unknown kind
    "sdf/local/robot/R1/selfie",         # unknown channel
    "sdf/local/robot//telemetry",        # empty id
])
def test_parse_rejects_malformed_topics(topic):
    with pytest.raises(TopicError):
        parse_device_topic(topic)


@pytest.mark.parametrize("bad", ["", "a/b", "a+b", "a#"])
def test_validate_id_rejects_mqtt_special_characters(bad):
    with pytest.raises(TopicError):
        validate_id(bad)


def test_device_topic_validates_id():
    with pytest.raises(TopicError):
        device_topic("local", "machine", "M/1", "status")


def test_fixed_topics():
    assert entities_topic("local") == "sdf/local/fleet/entities"
    assert chaos_topic("local") == "sdf/local/sim/chaos"
    assert bridge_subscriptions("local") == [
        "sdf/local/+/+/telemetry",
        "sdf/local/+/+/status",
        "sdf/local/+/+/event",
    ]
