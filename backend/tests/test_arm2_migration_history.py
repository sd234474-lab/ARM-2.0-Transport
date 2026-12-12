import json

import pytest
from arm2_migration_history import assert_history_extension, history_additions


def event(kind, identifier):
    return {
        "object_type": kind,
        "object_id": identifier,
        "operation": "CREATED",
        "actor_kind": "SYSTEM",
        "actor_id": "migration-test",
        "source": "arm2-migration",
        "correlation_id": "migration-test",
        "version_before": None,
        "version_after": 1,
        "changes": {"name": {"before": None, "after": "Initial record"}},
        "related_objects": [],
    }


def row(event_id, payload, occurred_at="2026-01-01T10:00:00+00:00"):
    return json.dumps({"event_id": event_id, "occurred_at": occurred_at, **payload})


OLD = event("TYPE", "TYPE-000001")
NEW = event("UNIT", "UNIT-000001")
PRIOR = row(10, OLD)


def test_matching_migration_additions_can_have_different_generated_ids_and_times():
    current = row(20, NEW, occurred_at="2026-01-02T10:00:00+00:00")
    assert_history_extension([PRIOR], [current, PRIOR], [NEW])


@pytest.mark.parametrize(
    ("retained", "error"),
    [
        ([], "lost or changed"),
        ([row(10, {**OLD, "source": "changed"})], "lost or changed"),
        ([row(10, OLD, occurred_at="2026-01-02T10:00:00+00:00")], "lost or changed"),
        ([row(11, OLD)], "lost or changed"),
        ([PRIOR, PRIOR], "Duplicate HIST event_id"),
    ],
    ids=["deleted", "modified", "retimed", "renumbered", "duplicate-id"],
)
def test_preservation_rejects_lost_changed_or_duplicate_previous_events(retained, error):
    with pytest.raises(AssertionError, match=error):
        assert_history_extension([PRIOR], [*retained, row(20, NEW)], [NEW])


@pytest.mark.parametrize("addition", [OLD, NEW, event("UNIT", "UNIT-999999")], ids=["copied-old", "duplicate-new", "unapproved"])
def test_extension_rejects_extra_events_even_from_a_system_migration(addition):
    with pytest.raises(AssertionError, match="Unexpected HIST additions"):
        assert_history_extension([PRIOR], [PRIOR, row(20, NEW), row(21, addition)], [NEW])


def test_extension_rejects_missing_or_changed_migration_payload():
    for additions in ([], [row(20, {**NEW, "related_objects": [{"unexpected": "relation"}]})]):
        with pytest.raises(AssertionError, match="Unexpected HIST additions"):
            assert_history_extension([PRIOR], [PRIOR, *additions], [NEW])


def test_extension_compares_decimal_payloads_without_binary_rounding():
    quoted = row(20, {**NEW, "changes": {"factor": {"before": None, "after": "0.1"}}})
    reference = quoted.replace('"0.1"', "0.100000000000000001")
    changed = quoted.replace('"0.1"', "0.100000000000000002")
    expected = history_additions([], [reference])
    assert_history_extension([PRIOR], [PRIOR, reference], expected)
    with pytest.raises(AssertionError, match="Unexpected HIST additions"):
        assert_history_extension([PRIOR], [PRIOR, changed], expected)
