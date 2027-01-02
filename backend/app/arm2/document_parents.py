"""Canonical parent shape for the platform document mechanism."""

import json
from itertools import combinations

PARENT_TYPES = ("CP", "ORG", "VEH", "CONTRACT")
PARENT_CHECK = " OR ".join(
    f"(parent_type='{kind}' AND parent_id ~ '^{kind}-[0-9]{{6,}}$')" for kind in PARENT_TYPES
)
KIND_PARENTS_CHECK = "applicable_object_types IN (" + ", ".join(
    f"'{json.dumps(allowed, separators=(',', ':'))}'::jsonb"
    for size in range(1, len(PARENT_TYPES) + 1)
    for allowed in combinations(PARENT_TYPES, size)
) + ")"
