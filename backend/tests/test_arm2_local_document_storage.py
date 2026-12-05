from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from os import link
from pathlib import Path
from stat import S_IMODE
from subprocess import run
from sys import executable
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from test_arm2_calibration_approval import letter, ok, prepare
from test_arm2_deletion import execute, mark, preview
from test_arm2_document_api import api as api
from test_arm2_document_file_api import accept, bundle, create, pdf, png, stage
from test_arm2_questionnaire_workflow import apply, choose, doc_kind, exported, upload, workbook

from app.arm2 import document_file_storage as files
from app.arm2.deletion_cleanup import clean_original
from app.arm2.document_file_models import DocumentFile
from app.arm2.document_local_storage import LocalDocumentStorage, fcntl, temporary_name
from app.arm2.file_read_guard import protected_cleanup
from app.auth import hasher
from app.config import Settings, settings
from app.integrations import YandexDisk, YandexDocumentStorage
from app.models import User

requires_posix = pytest.mark.skipif(fcntl is None, reason="LOCAL requires a POSIX container filesystem")


@pytest.fixture
def local_root(monkeypatch, tmp_path):
    root = tmp_path / "originals"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("ARM2_DOCUMENT_STORAGE_PROVIDER", "LOCAL")
    monkeypatch.setenv("ARM2_DOCUMENT_LOCAL_ROOT", str(root))
    monkeypatch.setenv("ARM2_TABLE_SIGNING_KEY", "synthetic-testing-key-" * 3)
    settings.cache_clear()

    def unexpected_network(*args, **kwargs):
        pytest.fail("LOCAL requested Yandex Disk")

    monkeypatch.setattr(YandexDisk, "request", unexpected_network)
    yield root
    settings.cache_clear()


@pytest.fixture
def local_qa(local_root, api):
    return (*api, local_root)


def physical(root, row):
    return root.joinpath(*files.original_parts(row.storage_ref, files.LOCAL_DOCUMENT_ROOT))


def file_path(url, revision, file):
    return f"{url}/revisions/{revision['id']}/files/{file['id']}"


def test_storage_configuration_keeps_disk_default_and_local_is_test_only(monkeypatch, tmp_path):
    monkeypatch.delenv("ARM2_DOCUMENT_STORAGE_PROVIDER", raising=False)
    monkeypatch.setenv("ARM2_DOCUMENT_DISK_ROOT", "ARM2_EXISTING/B3")
    assert type(files.storage()) is YandexDocumentStorage
    assert files.document_root() == "disk:/ARM2_EXISTING/B3"
    for extra in (
        {"app_env": "production"},
        {"organizations_enabled": True},
        {"arm2_document_local_root": "relative"},
        {"arm2_document_local_root": None},
        {"arm2_document_local_root": tmp_path / "data" / "inside-runtime"},
    ):
        with pytest.raises(ValidationError):
            Settings(**dict(app_env="test", arm2_document_storage_provider="LOCAL",
                            arm2_document_local_root=tmp_path / "originals") | extra)

    disk = files.storage()
    calls = []

    def reply(_self, method, route, **kwargs):
        calls.append((method, route, kwargs))
        return SimpleNamespace(status_code=404)

    monkeypatch.setattr(YandexDisk, "request", reply)
    assert disk.metadata("disk:/ARM2_EXISTING/B3/missing.pdf") is None
    assert calls == [("GET", "/resources", {"params": {"path": "disk:/ARM2_EXISTING/B3/missing.pdf",
                                                      "fields": "type,sha256,size"}, "timeout": 1.5})]
    monkeypatch.setenv("ARM2_DOCUMENT_DISK_ROOT", "arm2-local-origins-v1")
    with pytest.raises(files.StorageUnavailable, match="зарезервирован"):
        files.document_root()


@requires_posix
def test_local_confines_paths_and_never_replaces_unverified_original(tmp_path, local_root):
    adapter = files.storage()
    assert isinstance(adapter, LocalDocumentStorage)
    ref = files.LOCAL_DOCUMENT_ROOT + "/VEH/FILE-000001/original.pdf"
    data = b"immutable original"
    source = tmp_path / "source"
    source.write_bytes(data)
    expected = sha256(data).hexdigest()
    for bad in ("/tmp/absolute/file.pdf", ref.replace("/VEH/", "/../"), ref.replace("/VEH/", "/VEH\\escape/"),
                "disk:/foreign/VEH/FILE-000001/file.pdf"):
        with pytest.raises(files.StorageUnavailable):
            adapter.upload(source, bad, expected)
    with pytest.raises(files.StorageUnavailable):
        adapter.upload(source, ref, sha256(b"wrong").hexdigest())
    assert adapter.metadata(ref) is None
    assert not list(local_root.rglob(".arm2-upload-*"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: adapter.upload(source, ref, expected), range(2)))
    original = local_root / "VEH" / "FILE-000001" / "original.pdf"
    assert original.read_bytes() == data
    downloaded = tmp_path / "downloaded"
    adapter.download_document(ref, downloaded, expected, len(data))
    assert downloaded.read_bytes() == data and S_IMODE(downloaded.stat().st_mode) == 0o600
    source.write_bytes(b"other")
    with pytest.raises(files.StorageUnavailable):
        adapter.upload(source, ref, sha256(b"other").hexdigest())
    with pytest.raises(files.StorageUnavailable):
        adapter.trash_exchange_file(ref, sha256(b"other").hexdigest())
    assert original.read_bytes() == data

    outside = tmp_path / "outside"
    outside.mkdir()
    external = outside / "external.pdf"
    external.write_bytes(data)
    (local_root / "linked-directory").symlink_to(outside, target_is_directory=True)
    (original.parent / "linked-file.pdf").symlink_to(external)
    for linked_ref in (files.LOCAL_DOCUMENT_ROOT + "/linked-directory/FILE-000001/external.pdf",
                 ref.removesuffix("original.pdf") + "linked-file.pdf"):
        with pytest.raises(OSError):
            adapter.metadata(linked_ref)
        with pytest.raises(OSError):
            adapter.trash_exchange_file(linked_ref, expected)
    assert external.read_bytes() == data
    stranded = original.with_name(temporary_name(original.name))
    link(original, stranded)  # Interrupted after publishing the name, before discarding staging.
    assert adapter.metadata(ref)["sha256"] == expected
    adapter.trash_exchange_file(ref, expected)
    adapter.trash_exchange_file(ref, expected)
    assert adapter.metadata(ref) is None and not stranded.exists()


@requires_posix
@pytest.mark.parametrize("parent", ["cp", "org", "veh"])
def test_local_manual_revision_and_reopen(local_qa, parent):
    client, db, _, _, _, root = local_qa
    url = create(local_qa, parent)
    originals = [pdf("first"), png()]
    selection = [stage(client, url, data, f"source-{i}.bin") for i, data in enumerate(originals)]
    key = str(uuid4())
    result = ok(accept(client, url, 1, selection, key))
    assert result["document_version"] == 2
    assert ok(accept(client, url, 1, selection, key)) == result
    rev1 = bundle(client, url)["revisions"][0]
    for row, data in zip(rev1["files"], originals, strict=True):
        assert row["sha256"] == sha256(data).hexdigest()
        assert physical(root, db.get(DocumentFile, row["id"])).read_bytes() == data
        assert client.get(file_path(url, rev1, row) + "/download").content == data
        assert client.get(file_path(url, rev1, row) + "/preview").content == data

    replacement = stage(client, url, pdf("replaced"), "new.pdf")
    ok(accept(client, url, 2, [{"file_id": rev1["files"][0]["id"]}, replacement]))
    revision2, historical = bundle(client, url)["revisions"]
    assert historical == rev1
    assert revision2["files"][0]["id"] == rev1["files"][0]["id"]
    assert client.get(file_path(url, rev1, rev1["files"][1]) + "/download").content == originals[1]
    history = ok(client.get("/api/arm2/history/DOCUMENT/" + url.split("/")[-1]))
    assert len(history) == 3 and ok(client.get(url))["version"] == 3

    if parent == "cp":
        # Separate interpreter, new application lifespan and fresh authentication against the same DB.
        script = """
import sys
from fastapi.testclient import TestClient
from app.api import app
with TestClient(app) as c:
    assert c.post("/api/auth/login", json={"login": "document-admin", "password": "document-test-password"}).status_code == 200
    assert c.get(sys.argv[1]).content == b"%PDF-1.4\\nfirst\\n%%EOF\\n"
"""
        reopened = run([executable, "-c", script, file_path(url, revision2, revision2["files"][0]) + "/download"],
                       cwd=Path(__file__).parents[1], timeout=45, capture_output=True)
        assert reopened.returncode == 0, reopened.stderr.decode(errors="replace")


@requires_posix
def test_local_legacy_questionnaire_roundtrip(local_qa):
    import io
    import zipfile

    from test_arm2_questionnaire_workflow import transport

    client, db, _, _, _, root = local_qa
    kind = doc_kind(client, "Карточка предприятия", "CP")
    office = pdf("original B5 partner document")
    book = workbook({"B5": "ООО", "B12": "Synthetic LOCAL CP", "B27": "ДА", "B28": "original.pdf"})
    draft = choose(client, upload(client, transport(book, {"original.pdf": office}), True),
                   cp_target="new", cp_fields=["type", "name"],
                   documents={"company": {"kind_id": kind, "accept": True}})
    receipt, body = apply(client, draft)
    assert apply(client, draft, body=body)[0] == receipt
    row = db.scalars(select(DocumentFile)).one()
    assert physical(root, row).read_bytes() == office and row.sha256 == sha256(office).hexdigest()
    url = f"/api/arm2/cp/{receipt['cp_id']}/documents/{row.document_id}"
    rev = bundle(client, url)["revisions"][0]
    assert client.get(file_path(url, rev, rev["files"][0]) + "/preview").content == office

    package = exported(client, receipt["cp_id"])
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        originals = [name for name in archive.namelist() if name.startswith("files/")]
        assert len(originals) == 1 and archive.read(originals[0]) == office
    current = choose(client, upload(client, package, True), cp_target=receipt["cp_id"])
    assert apply(client, current)[0]["no_op"]
    assert db.scalars(select(DocumentFile.id)).all() == [row.id]
    assert bundle(client, url)["revisions"] == [rev]


@requires_posix
def test_local_approval_and_verified_customer_response(local_qa):
    client, db, _, _, _, root = local_qa
    # prepare confirms each calibration against its B3 original before generating the letter.
    rows = prepare(local_qa)
    body, result = letter(client, rows)
    accepted = ok(result, 201)
    assert ok(client.post("/api/arm2/approvals/letter", json=body), 201) == accepted
    path = "/api/arm2/approvals/" + accepted["request_id"]
    request = ok(client.get(path))
    assert all(decision["state"] == "PENDING" for decision in request["decisions"])
    package_id = request["package_file_id"]
    package = client.get(f"{path}/files/{package_id}/download")
    assert package.status_code == 200 and package.content.startswith(b"PK")
    assert physical(root, db.get(DocumentFile, package_id)).read_bytes() == package.content

    answer = png()
    stage_id = str(uuid4())
    ok(client.put(f"{path}/response-stages/{stage_id}?name=answer.png", content=answer))
    command = {"command_id": str(uuid4()), "expected_version": request["version"], "stage_id": stage_id,
               "decisions": [{"vehicle_id": row["vehicle_id"], "expected_version": row["version"], "state": "APPROVED"}
                             for row in request["decisions"]]}
    response = ok(client.post(path + "/response", json=command))
    assert ok(client.post(path + "/response", json=command)) == response
    reopened = ok(client.get(path))
    file = db.get(DocumentFile, reopened["response_file_ids"][0])
    assert physical(root, file).read_bytes() == answer
    assert client.get(f"{path}/files/{file.id}/download").content == answer


@requires_posix
def test_local_failure_retry_permissions_and_del(local_qa):
    client, db, _, parents, _, root = local_qa
    url = create(local_qa, "cp")
    doc_id = url.split("/")[-1]
    first = pdf("old accepted")
    ok(accept(client, url, 1, [stage(client, url, first)]))
    initial = bundle(client, url)["revisions"][0]
    old = db.get(DocumentFile, initial["files"][0]["id"])
    initial_path = physical(root, old)
    selected = [stage(client, url, pdf("retry"))]
    key = str(uuid4())
    offline = root.rename(root.with_name("offline"))
    try:
        failed = accept(client, url, 2, selected, key)
        assert failed.status_code == 503 and str(root) not in failed.text
        assert ok(client.get(url))["version"] == 2
        assert bundle(client, url)["revisions"] == [initial]
    finally:
        offline.rename(root)
    assert initial_path.read_bytes() == first
    assert ok(accept(client, url, 2, selected, key))["document_version"] == 3
    assert accept(client, url, 2, selected).status_code == 409
    current, historical = bundle(client, url)["revisions"]
    assert historical == initial
    filename = file_path(url, historical, historical["files"][0])
    initial_path.write_bytes(b"corrupted")
    assert client.get(filename + "/download").status_code == 503
    assert ok(client.get(url))["version"] == 3
    initial_path.write_bytes(first)
    assert client.get(filename + "/download").content == first

    db.add(User(login="limited", name="Limited", password_hash=hasher.hash("synthetic-local-password"),
                role="OPERATOR", active=True, permissions=[]))
    db.commit()
    with TestClient(client.app) as limited:
        ok(limited.post("/api/auth/login", json={"login": "limited", "password": "synthetic-local-password"}))
        assert limited.get(filename + "/download").status_code == 403

    mark(client, "CP", parents["cp"])
    assert not preview(client, ("CP", parents["cp"]))["can_execute"]
    cleanup_item = {"id": old.id, "storage_ref": old.storage_ref, "sha256": old.sha256, "size": old.size}
    assert clean_original(db.get_bind(), cleanup_item, lambda *_: None)["code"] == "REFERENCED"
    assert initial_path.read_bytes() == first
    mark(client, "DOCUMENT", doc_id)
    offered = preview(client, ("CP", parents["cp"]), ("DOCUMENT", doc_id))
    assert offered["can_execute"]
    ok(execute(client, offered["id"]))
    deadline = monotonic() + 10
    batch_path = "/api/arm2/deletion/batches/" + offered["id"]
    while ok(client.get(batch_path))["state"] != "COMPLETED" and monotonic() < deadline:
        sleep(0.1)
    assert ok(client.get(batch_path))["state"] == "COMPLETED"
    assert not initial_path.exists() and not list(root.rglob("*.pdf"))
    with protected_cleanup(db.get_bind()):
        assert clean_original(db.get_bind(), cleanup_item, lambda *_: None) is None
    assert ok(client.get("/api/arm2/history/DOCUMENT/" + doc_id))[0]["operation"] == "DELETED"


@requires_posix
def test_startup_refuses_local_on_existing_disk_originals(api, monkeypatch, tmp_path):
    from test_arm2_document_file_api import FakeDisk

    client, _, _, _, _ = api
    with monkeypatch.context() as mock:
        provider = FakeDisk(tmp_path / "fake-disk")
        mock.setattr(files, "storage", lambda: provider)
        mock.setenv("ARM2_DOCUMENT_DISK_ROOT", "ARM2_EXISTING")
        url = create((*api, provider), "cp")
        ok(accept(client, url, 1, [stage(client, url, pdf("accepted on another provider"))]))
    monkeypatch.setenv("ARM2_DOCUMENT_STORAGE_PROVIDER", "LOCAL")
    local = tmp_path / "originals"
    local.mkdir(mode=0o700)
    monkeypatch.setenv("ARM2_DOCUMENT_LOCAL_ROOT", str(local))
    settings.cache_clear()
    with pytest.raises(files.StorageUnavailable, match="требуется миграция"):
        with TestClient(client.app):
            pytest.fail("startup accepted an incompatible document database")
    assert not list(local.iterdir())
