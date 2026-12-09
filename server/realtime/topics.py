import re

ALL_GROUP = "realtime.all"

# No sign, no leading zeros, at most 18 digits so the id fits a bigint.
_TOPIC = re.compile(r"(?:division|registration):(?:0|[1-9][0-9]{0,17})")


def parse_topic(topic: object) -> str | None:
    if isinstance(topic, str) and _TOPIC.fullmatch(topic):
        return topic
    return None


def group_name(topic: str) -> str:
    return topic.replace(":", ".")
