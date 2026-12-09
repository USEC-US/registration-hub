import pytest

from realtime.topics import group_name, parse_topic


@pytest.mark.parametrize(
    "topic", ["division:1", "registration:45", "division:123456789012345678"]
)
def test_valid_topics(topic):
    assert parse_topic(topic) == topic


@pytest.mark.parametrize(
    "topic",
    [
        "division:",
        "division:01",
        "division:-1",
        "stage:1",
        "division:1 ",
        "registration:1:2",
        12,
        None,
        "division:1234567890123456789",
    ],
)
def test_invalid_topics(topic):
    assert parse_topic(topic) is None


def test_group_name():
    assert group_name("division:12") == "division.12"
