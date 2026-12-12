"""Assertions for preserving old HIST and comparing migration additions."""

import json
from collections import Counter
from decimal import Decimal


def _by_event_id(rows):
    indexed = {json.loads(row)["event_id"]: row for row in rows}
    assert len(indexed) == len(rows), "Duplicate HIST event_id"
    return indexed


def history_additions(before, after):
    """Return full payloads of new events after proving old rows are identical."""
    old, current = _by_event_id(before), _by_event_id(after)
    assert {event_id: current.get(event_id) for event_id in old} == old, "Existing HIST events were lost or changed"
    additions = []
    for event_id in current.keys() - old.keys():
        event = json.loads(current[event_id], parse_float=Decimal)
        del event["event_id"], event["occurred_at"]
        additions.append(event)
    return additions


def _payload_key(value):
    """Keep JSON types and numeric precision while ignoring object key order."""
    kind = type(value)
    if kind is dict:
        value = tuple((key, _payload_key(item)) for key, item in sorted(value.items()))
    elif kind is list:
        value = tuple(map(_payload_key, value))
    elif kind is Decimal:
        value = value.as_tuple()
    return kind, value


def assert_history_extension(before, after, expected_additions):
    additions = history_additions(before, after)
    assert Counter(map(_payload_key, additions)) == Counter(map(_payload_key, expected_additions)), "Unexpected HIST additions"
