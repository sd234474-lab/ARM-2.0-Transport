import hashlib
import json

import pytest

from app.arm2.contract_input import ManifestError, dry_run


@pytest.fixture
def package(tmp_path):
    source = b"synthetic manifest evidence"
    (tmp_path / "source.txt").write_bytes(source)
    evidence = {"source": "synthetic", "sheet": "контроль", "row": 1}
    manifest = {
        "format": "CONTRACT-FOUNDATION-01", "target": "arm2-issue101-test",
        "base_sha": "a" * 40,
        "sources": [{"key": "synthetic", "file": "source.txt", "sha256": hashlib.sha256(source).hexdigest()}],
        "reuse": [{"key": "unit", "kind": "UNIT", "identifier": "UNIT-000001", "witness": "СИ", "evidence": evidence}],
        "attachments": [], "unresolved": [evidence],
        "actions": [{"key": "work", "action": "work", "evidence": evidence,
                     "references": {"unit_id": {"ref": "unit"}}, "values": {"name": "Уборка"}}],
        "control": [{"key": "contract-total", "value": "57.22", "evidence": evidence}],
    }
    return tmp_path / "manifest.json", manifest


def run(package):
    path, content = package
    path.write_text(json.dumps(content), encoding="utf-8")
    return dry_run(path)


def test_dry_run_counts_and_deterministic_hash(package):
    first = run(package)
    assert first["input_check"] == "OPEN" and first["open_evidence"] == 1
    assert first["existing"] == 1 and first["actions"] == {"work": 1}
    assert run(package) == first
    (package[0].parent / "source.txt").write_bytes(b"edited")
    with pytest.raises(ManifestError, match="SHA-256"):
        run(package)


@pytest.mark.parametrize("case", ["missing", "duplicate", "stale-id", "raw-id", "bad-path", "unsigned", "wrong-target"])
def test_dry_run_rejects_unverified_entries(package, case):
    _, content = package
    entry = content["actions"][0]
    if case == "missing":
        entry["references"]["unit_id"]["ref"] = "missing"
    elif case == "duplicate":
        content["actions"].append(entry)
    elif case == "stale-id":
        content["reuse"][0]["identifier"] = "ORG-000001"
    elif case == "raw-id":
        entry["references"] = {}
        entry["values"]["unit_id"] = "UNIT-000001"
    elif case == "bad-path":
        content["sources"][0]["file"] = "../source.txt"
    elif case == "unsigned":
        content["actions"].append({"key": "approve", "action": "approve", "parent": "work",
                                   "evidence": entry["evidence"]})
    elif case == "wrong-target":
        content["target"] = "production"
    with pytest.raises(ManifestError):
        run(package)
