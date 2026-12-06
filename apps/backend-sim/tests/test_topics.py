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


@pytest.mark.parametrize("bad", ["", "a/b", "a+b", "a#", "a\0b"])
def test_validate_id_rejects_mqtt_special_characters(bad):
    with pytest.raises(TopicError):
        validate_id(bad)


@pytest.mark.parametrize("bad", ["", "a/b", "a+b", "a#", "a\0b"])
def test_device_topic_rejects_bad_site(bad):
    with pytest.raises(TopicError):
        device_topic(bad, "robot", "R1", "telemetry")


@pytest.mark.parametrize("bad", ["", "a/b", "a+b", "a#", "a\0b"])
def test_entities_topic_rejects_bad_site(bad):
    with pytest.raises(TopicError):
        entities_topic(bad)


@pytest.mark.parametrize("bad", ["", "a/b", "a+b", "a#", "a\0b"])
def test_chaos_topic_rejects_bad_site(bad):
    with pytest.raises(TopicError):
        chaos_topic(bad)


@pytest.mark.parametrize("bad", ["", "a/b", "a+b", "a#", "a\0b"])
def test_bridge_subscriptions_rejects_bad_site(bad):
    with pytest.raises(TopicError):
        bridge_subscriptions(bad)


def test_valid_site_still_works_everywhere():
    assert device_topic("local", "robot", "R1", "telemetry") == "sdf/local/robot/R1/telemetry"
    assert entities_topic("local") == "sdf/local/fleet/entities"
    assert chaos_topic("local") == "sdf/local/sim/chaos"
    assert bridge_subscriptions("local")[0] == "sdf/local/+/+/telemetry"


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
