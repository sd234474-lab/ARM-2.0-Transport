"""Exercise initial contract and work entry points with an isolated PostgreSQL database."""

import hashlib
import json
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from test_arm2_deletion import execute, mark, ok, preview
from test_arm2_document_file_api import FakeDisk, accept, bundle, pdf, stage
from test_arm2_units import GROUPS, group, login_as, unit
from test_arm2_units import directory as directory

from app.arm2 import contract_import, document_file_storage
from app.arm2.contract_input import Action, ManifestError
from app.arm2.contract_models import Contract, ContractImportReceipt
from app.arm2.document_file_models import DocumentFile
from app.arm2.work_models import Work
from app.models import User

WORKS = "/api/arm2/works"
CONTRACTS = "/api/arm2/contract"


def test_owner_confirmation_is_not_a_verified_signature():
    evidence = {"source": "decision", "sheet": "Применимость", "row": 1}
    request = {"action": "approve", "key": "ok", "parent": "rev", "evidence": evidence}
    with pytest.raises(ValueError, match="подтверждение владельца"):
        Action.model_validate(request)
    request["owner_confirmation"] = evidence
    assert Action.model_validate(request).verified_signature is False
    with pytest.raises(ValueError, match="фактическое основание"):
        Action.model_validate({**request, "verified_signature": True})


def test_work_hierarchy_versions_and_unit_archive(directory):
    client, _ = directory
    measurement = group(client)
    quantity = unit(client, measurement["id"])
    parent = ok(client.post(WORKS, json={"name": "Уборка"}), 201)
    child = ok(client.post(WORKS, json={
        "name": "Сбор мусора", "parent_id": parent["id"], "unit_id": quantity["id"],
    }), 201)
    assert child["parent_name"] == parent["name"]
    assert child["unit_symbol"] == quantity["symbol"]
    no_op = ok(client.put(f"{WORKS}/{child['id']}", json={
        "name": child["name"], "parent_id": parent["id"], "unit_id": quantity["id"], "expected_version": 1,
    }))
    assert no_op["version"] == 1
    cycle = client.put(f"{WORKS}/{parent['id']}", json={
        "name": parent["name"], "parent_id": child["id"], "expected_version": 1,
    })
    assert cycle.status_code == 409
    updated = ok(client.put(f"{GROUPS}/{measurement['id']}", json={
        "name": measurement["name"], "expected_version": 1, "archive_state": "ARCHIVED",
    }))
    assert updated["version"] == 2
    assert measurement["id"] not in {row["id"] for row in ok(client.get(GROUPS))}
    assert measurement["id"] in {row["id"] for row in ok(client.get(GROUPS, params={"include_archive": True}))}
    assert child["unit_id"] == ok(client.get(f"{WORKS}/{child['id']}"))["unit_id"]
    assert client.post(WORKS, json={"name": "Новое назначение", "unit_id": quantity["id"]}).status_code == 422
    login_as(client, "no-units")
    assert client.get(WORKS).status_code == 403
    assert client.post(WORKS, json={"name": "Запрещено"}).status_code == 403


def test_contract_card_document_parent_and_access(directory):
    client, _ = directory
    contract = ok(client.post(CONTRACTS, json={
        "kind": "MK", "number": "СИНТЕТИЧЕСКИЙ-1", "name": "Тестовый договор", "service_from": "2026-01-01",
    }), 201)
    path = f"{CONTRACTS}/{contract['id']}"
    search = ok(client.get(CONTRACTS + "/search", params={"q": "синтетический", "kind": "MK"}))
    assert {item["id"] for item in search["items"]} == {contract["id"]}
    assert ok(client.put(path, json={"kind": "MK", "expected_version": 1, "note": "Примечание"}))["version"] == 2
    assert client.put(path, json={"kind": "MK", "expected_version": 1, "note": "Конфликт"}).status_code == 409
    assert ok(client.get(path))["note"] == "Примечание"
    doc_type = ok(client.post("/api/arm2/document-kinds", json={
        "name": "Основание договора", "applicable_object_types": ["CONTRACT"], "max_current_documents": None,
    }), 201)
    doc = ok(client.post(path + "/documents", json={"name": "Договор", "kind_ref": doc_type["id"]}), 201)
    assert doc["parent_type"] == "CONTRACT"
    assert doc["parent_id"] == contract["id"]
    assert ok(client.get(path + "/documents/" + doc["id"]))["id"] == doc["id"]
    login_as(client, "no-units")
    assert client.get(path).status_code == 403
    assert client.get(path + "/revisions/CONTRACT-REV-000001/matrix").status_code == 403
    assert client.get(path + "/documents/" + doc["id"]).status_code == 403


@pytest.mark.parametrize("from_amendment", [False, True, "draft", "balance"])
def test_municipal_revision_preview_approval_and_replay(directory, monkeypatch, tmp_path, from_amendment):
    client, db = directory
    fake = FakeDisk(tmp_path / "disk")
    monkeypatch.setattr(document_file_storage, "storage", lambda: fake)
    monkeypatch.setenv("ARM2_DOCUMENT_DISK_ROOT", "ARM2_TEST/CONTRACTS")
    cp = ok(client.post("/api/arm2/counterparties", json={"name": "Заказчик", "type": "Юридическое лицо"}), 201)
    org = ok(client.post("/api/arm2/organizations", json={"name": "Исполнитель"}), 201)
    measurement = group(client)
    work = ok(client.post(WORKS, json={"name": "Тестовая услуга", "unit_id": measurement["base_unit_id"]}), 201)
    contract = ok(client.post(CONTRACTS, json={
        "kind": "MK", "name": "Тестовый контракт", "number": "СИНТ-1", "subject": "Синтетический пример",
        "customer_cp_id": cp["id"], "contractor_org_id": org["id"],
        "service_from": "2026-01-01", "service_to": "2026-01-31", "term_end": "2026-02-10",
        "document_date": "2026-01-01",
    }), 201)
    path = f"{CONTRACTS}/{contract['id']}"
    kind = ok(client.post("/api/arm2/document-kinds", json={
        "name": "Основание", "applicable_object_types": ["CONTRACT"], "max_current_documents": None,
    }), 201)
    doc = ok(client.post(path + "/documents", json={"name": "Подписанный контракт", "kind_ref": kind["id"]}), 201)
    doc_path = path + "/documents/" + doc["id"]
    originals = [stage(client, doc_path, pdf(), "Контракт.pdf")]
    if from_amendment:
        originals.append(stage(client, doc_path, pdf("effective"), "ДС1.pdf"))
    ok(accept(client, doc_path, 1, originals))
    accepted = bundle(client, doc_path)["revisions"][0]
    revision_body = {"contract_version": 1, "basis_kind": "ORIGINAL",
        "document_date": "2026-01-01", "effective_from": "2026-01-01",
        "signed_amount": "18.000", "basis_document_id": doc["id"], "basis_document_revision_id": accepted["id"]}
    assert contract["document_date"] == "2026-01-01" and contract["signed_on"] is None
    initial = {**revision_body, "basis_kind": "AMENDMENT", "document_date": "2026-01-21"}
    if from_amendment:
        assert client.post(path + "/revisions", json={**initial, "effective_from": "2026-01-02"}).status_code == 422
    else:
        assert client.post(path + "/revisions", json=initial).status_code == 422
    revision = ok(client.post(path + "/revisions", json=initial if from_amendment else revision_body), 201)["revision"]
    rev_path = path + "/revisions/" + revision["id"]
    dates = {"valid_from": "2026-01-01", "valid_to": "2026-02-01", "source_locator": "Тест, приложение"}
    stage_command = {"contract_version": 2, "expected_version": 1,
        "group": "stages", "identity": {"number": "1", "name": "Январь"},
        "values": {**dates, "valid_to": "2026-02-11", "approved_amount": "18.00"}}
    assert client.post(rev_path + "/conditions", json={**stage_command,
        "values": {**stage_command["values"], "valid_to": "2026-02-12"}}).status_code == 422
    first = ok(client.post(rev_path + "/conditions", json=stage_command), 201)
    assert first["condition"]["valid_to"] == "2026-02-11"
    rate_command = {"contract_version": 3, "expected_version": 2,
        "group": "rates", "identity": {"stage_id": first["condition"]["stage_id"], "position": "1",
                                      "source_mk_rc_id": None},
        "values": {**dates, "name": "Тестовая работа", "work_id": work["id"], "unit_id": work["unit_id"],
                   "volume": "5", "tariff": "2.5", "amount": "12.50", "method": "DIRECT", "scope_level": "STAGE"}}
    assert client.post(rev_path + "/conditions", json={**rate_command,
        "values": {**rate_command["values"], "valid_to": "2026-02-11"}}).status_code == 422
    rate = ok(client.post(rev_path + "/conditions", json=rate_command), 201)
    assert rate["revision_version"] == 3
    points = "/api/arm2/territories"
    territory = ok(client.post(points + "/TERR", json={"name": "Испытательная территория", "valid_from": "2026-01-01"}), 201)
    cell_a = ok(client.post(points + "/CELL", json={
        "name": "Клетка А", "valid_from": "2026-01-01", "territory_id": territory["id"],
    }), 201)
    cell_b = ok(client.post(points + "/CELL", json={
        "name": "Клетка Б", "valid_from": "2026-01-01", "territory_id": territory["id"],
    }), 201)
    area = ok(client.post(rev_path + "/conditions", json={"contract_version": 4, "expected_version": 3,
        "group": "areas", "identity": {"territory_id": territory["id"], "source_name": "Участок договора",
                                         "source_locator": "Тест"},
        "values": dates}), 201)
    op = ok(client.post(path + "/physical-work", json={"contract_version": 5, "name": "Учётная площадь",
                                                       "unit_id": work["unit_id"]}), 201)["item"]
    amount = ok(client.post(rev_path + "/conditions", json={"contract_version": 6, "expected_version": 4,
        "group": "quantities", "values": {**dates, "op_id": op["id"], "area_id": area["condition"]["area_id"],
                                         "value": "5.5", "status": "VALUE", "supersedes_id": None,
                                         "printed_total": None}}), 201)["condition"]
    if from_amendment == "balance":
        second = ok(client.post(points + "/TERR", json={
            "name": "Вторая территория", "valid_from": "2026-01-01"}), 201)
        other = ok(client.post(rev_path + "/conditions", json={"contract_version": 7, "expected_version": 5,
            "group": "areas", "identity": {"territory_id": second["id"], "source_name": "Второй",
                                          "source_locator": "Тест 2"}, "values": dates}), 201)["condition"]
        ok(client.post(rev_path + "/conditions", json={"contract_version": 8, "expected_version": 6,
            "group": "quantities", "values": {**dates, "op_id": op["id"], "area_id": other["area_id"],
                                              "supersedes_id": None, "printed_total": None, "value": "2.755", "status": "VALUE"}}), 201)
        rate2 = ok(client.post(rev_path + "/conditions", json={"contract_version": 9, "expected_version": 7,
            "group": "rates", "identity": {"stage_id": first["condition"]["stage_id"], "source_mk_rc_id": None, "position": "2"},
            "values": {**dates, "name": "Площадь", "work_id": work["id"], "unit_id": work["unit_id"],
                       "volume": "5.5", "tariff": "1", "amount": "5.50", "method": "SINGLE_OP", "scope_level": "AREA"},
            "operands": [{"op_id": op["id"], "rc_id": None, "area_id": None, "numerator": 1, "denominator": 1}],
        }), 201)["condition"]
        price = rev_path + "/price"
        result = ok(client.post(price, json={"contract_version": 10, "expected_version": 8, "save": True,
            "op": amount["id"], "fields": {"value": "2.745"}, "reason": "Проверка округления"}))
        for index, confirm in enumerate((True, False)):
            check = ok(client.get(price))["stages"][0]["lines"][1]["balance"]
            assert check["possible"] and check["delta"] == "-0.01"
            result = ok(client.post(price, json={"contract_version": result["contract_version"],
                "expected_version": result["revision_version"], "term": rate2["id"], "save": True,
                "confirm": confirm, "token": check["token"], "target": check["target"], "reason": "Проверка"}))
            view = ok(client.get(rev_path + "/ledger?day=2026-01-15&term=" + str(rate2["id"])))[0]
            assert view["balance"]["residual"] == ("0" if confirm else "-0.01")
            assert view["total"]["final"] == ("5.5" if confirm else "5.51")
            assert "history" not in ok(client.get(price + "?history=false"))["stages"][0]["lines"][1]["balance"]
            history = ok(client.get(rev_path + "/balance-history/" + str(rate2["id"])))
            assert len(history) == index + 1 and history[-1]["confirm"] is confirm
            assert len(ok(client.get(price))["stages"][0]["lines"][1]["balance"]["history"]) == index + 1
        return
    cell_rate = ok(client.post(rev_path + "/conditions", json={"contract_version": 7, "expected_version": 5,
        "group": "rates", "identity": {"stage_id": first["condition"]["stage_id"], "position": "2",
                                       "source_mk_rc_id": None},
        "values": {**dates, "name": "Площадь по клеткам", "work_id": work["id"], "unit_id": work["unit_id"],
                   "area_id": area["condition"]["area_id"], "volume": "5.5", "tariff": "1", "amount": "5.5",
                   "method": "SINGLE_OP", "scope_level": "CELL"},
        "operands": [{"op_id": op["id"], "rc_id": None, "area_id": None, "numerator": 1, "denominator": 1}],
    }), 201)["condition"]
    report = ok(client.get(rev_path + "/preview"))
    assert report == {"total": "18.00", "signed_amount": "18.000", "stage_count": 1, "rate_count": 2,
                      "matches_signed_amount": True}
    price = rev_path + "/price"
    assert ok(client.get(price))["match"]
    if from_amendment == "draft":
        command = {"contract_version": 8, "expected_version": 6, "term": cell_rate["id"],
                   "fields": {"amount": None, "volume": None}, "reason": "Уточнение", "save": True}
        result = ok(client.post(price, json=command))
        assert not result["after"]["match"]
        line = ok(client.get(price))["stages"][0]["lines"][1]
        assert line["volume"]["calc"] == "5.5" and line["volume"]["signed"] is None
        assert line["amount"]["delta"] is None
        assert client.get(rev_path + "/preview").status_code == 422
        assert client.post(price, json=command).status_code == 409
        ok(client.post(price, json={**command, "expected_version": result["revision_version"],
                                    "contract_version": result["contract_version"],
                                    "fields": {"amount": "5.50", "volume": "5.5"}}))
        assert ok(client.get(price))["match"]
        return
    dry = {"contract_version": 8, "expected_version": 6, "op": amount["id"], "fields": {"value": "105.5"}}
    modified = ok(client.post(price, json=dry))
    assert modified["after"]["amount"]["calc"] == "118"
    assert modified["after"]["amount"]["change"] == "100"
    assert not modified["after"]["match"]
    assert ok(client.get(price))["amount"]["calc"] == "18"
    assert client.post(price, json={**dry, "expected_version": 5}).status_code == 409
    with monkeypatch.context() as patch:
        patch.setattr("app.arm2.contract_price.has_permission", lambda *_: False)
        assert client.get(price).status_code == 403
    action = {"contract_version": 8, "expected_version": 6, "key": str(uuid4())}
    result = ok(client.post(rev_path + "/approve", json=action))
    assert result == {"contract_version": 9, "revision_version": 7}
    assert ok(client.post(rev_path + "/approve", json=action)) == result
    approved = ok(client.get(rev_path))
    assert approved["state"] == "APPROVED"
    assert approved["signed_on"] is None
    assert approved["document_date"] == ("2026-01-21" if from_amendment else "2026-01-01")
    assert approved["effective_from"] == "2026-01-01"
    assert approved["predecessor_id"] is None
    assert len(bundle(client, doc_path)["revisions"][0]["files"]) == len(originals)
    assert db.get(Contract, contract["id"]).signed_on is None
    with pytest.raises(IntegrityError, match="approved contract condition"), db.begin_nested():
        db.execute(text("UPDATE arm2_contract_rc_terms SET tariff=999 WHERE id=:id"), {"id": rate["condition"]["id"]})
    db.rollback()
    assert client.post(rev_path + "/conditions", json={"contract_version": 9, "expected_version": 7,
        "group": "stages", "values": {**dates, "stage_id": first["condition"]["stage_id"],
                                      "approved_amount": "12.50"}}).status_code == 422
    assert client.post(doc_path + "/corrections", json={"expected_version": 2,
        "idempotency_key": str(uuid4()), "file_id": accepted["files"][0]["id"]}).status_code == 409
    distribution_path = path + "/cell-versions"
    definition = {"contract_version": 9, "op_id": op["id"], "territory_id": territory["id"],
        "basis_ids": [amount["id"]], "method": "EVEN", "certainty": "CONDITIONAL", "coverage": "COMPLETE", **dates}
    assert client.post(distribution_path, json={**definition, "items": [{"cell_id": cell_a["id"]}]}).status_code == 422
    split = ok(client.post(distribution_path, json={**definition,
        "items": [{"cell_id": cell_a["id"]}, {"cell_id": cell_b["id"]}]}), 201)
    assert split["items"] == {cell["id"]: {"numerator": "11", "denominator": "4"} for cell in (cell_a, cell_b)}
    confirmed = ok(client.post(f"{distribution_path}/{split['version']['id']}/approve", json={
        "contract_version": split["contract_version"], "expected_version": split["version"]["version"]}))
    assert confirmed["version"]["state"] == "APPROVED"
    assert confirmed["remaining"] == {"numerator": "0", "denominator": "1"}
    matrix = rev_path + "/matrix"
    view = ok(client.get(matrix))
    entry = view["rows"][0]["values"][view["areas"][0]["id"]]
    assert entry["id"] == amount["id"] and entry["value"] == "5.5"
    link = matrix + "/" + entry["id"]
    when = "?day=2026-01-15"
    assert client.get(link + "/cells?day=2026-02-01").status_code == 404
    assert client.get(link + "/cells" + when + "&version_id=other").status_code == 404
    with monkeypatch.context() as patch:
        patch.setattr("app.arm2.contract_matrix.has_permission", lambda *_: False)
        assert ok(client.get(matrix))["rows"][0]["unit"] is None
        for tab in ("rates", "cells"):
            assert client.get(link + "/" + tab + when).status_code == 403
    distribution = ok(client.get(link + "/cells" + when))
    assert distribution["selected"] == split["version"]["id"]
    assert distribution["versions"][0]["current"]
    assert distribution["remaining"] == "0" and distribution["allocated"] == "11/2"
    assert distribution["items"] == [{"name": name, "volume": "11/4", "share": "1/2"}
                                     for name in ("Клетка А", "Клетка Б")]
    parts = price + "/" + str(cell_rate["id"]) + when + "&area=" + area["condition"]["area_id"]
    cell_url = rev_path + "/ledger-cells" + when + "&area="
    assert ok(client.get(cell_url + area["condition"]["area_id"])) == ["Клетка А", "Клетка Б"]
    assert client.get(cell_url + "other").status_code == 404
    ledger = rev_path + "/ledger" + when + "&term=" + str(cell_rate["id"])
    view = ok(client.get(ledger + "&selected=other"))[0]
    assert view["total"]["cost"] == "5.5" and view["subset"]["cost"] is None
    assert view["columns"][0]["base"] == "5.5"
    assert ok(client.get(ledger))[0]["subset"] == view["total"]
    with monkeypatch.context() as patch:
        patch.setattr("app.arm2.contract_price.has_permission", lambda *_: False)
        assert client.get(ledger).status_code == 403
    chosen = "&chosen=" + cell_a["id"]
    estimate = ok(client.get(parts + chosen + chosen))
    assert estimate["complete"] and estimate["estimate"]["cost"] == "2.75"
    assert client.get(parts + "&chosen=foreign").status_code == 422
    linked = ok(client.get(link + "/rates" + when))
    assert len(linked) == 1 and linked[0]["position"] == "2" and linked[0]["contribution"] == "11/2"
    breakdown = rev_path + f"/rates/{cell_rate['rc_id']}/breakdown"
    parameters = {"day": "2026-01-15", "calculation_date": "2026-01-31"}
    area_parts = ok(client.get(breakdown, params={**parameters, "level": "AREA"}))
    assert [row["volume"] for row in area_parts] == [{"numerator": "11", "denominator": "2"}]
    cell_parts = ok(client.get(breakdown, params={**parameters, "level": "CELL"}))
    assert [(row["cell"], row["volume"], row["cost"]) for row in cell_parts] == [
        (name, {"numerator": "11", "denominator": "4"}, {"numerator": "11", "denominator": "4"})
        for name in ("Клетка А", "Клетка Б")]
    with pytest.raises(IntegrityError, match="approved cell distribution"), db.begin_nested():
        db.execute(text("UPDATE arm2_contract_cell_items SET volume=0 WHERE version_id=:id"),
                   {"id": split["version"]["id"]})
    db.rollback()
    subcontract = ok(client.post(CONTRACTS, json={
        "kind": "SUB", "name": "Испытательный субподряд", "number": "СИНТ-1-1", "subject": "Синтетический пример",
        "customer_org_id": org["id"], "contractor_cp_id": cp["id"], "document_date": "2026-01-01",
        "service_from": "2026-01-01", "service_to": "2026-01-31",
    }), 201)
    sub_path = f"{CONTRACTS}/{subcontract['id']}"
    sub_doc = ok(client.post(sub_path + "/documents", json={"name": "Субподряд", "kind_ref": kind["id"]}), 201)
    sub_doc_path = sub_path + "/documents/" + sub_doc["id"]
    ok(accept(client, sub_doc_path, 1, [stage(client, sub_doc_path, pdf("sub"), "Субподряд.pdf")]))
    sub_basis = bundle(client, sub_doc_path)["revisions"][0]
    sub_rev = ok(client.post(sub_path + "/revisions", json={**revision_body, "signed_amount": "4.50",
        "basis_document_id": sub_doc["id"], "basis_document_revision_id": sub_basis["id"]}), 201)["revision"]
    sub_rev_path = sub_path + "/revisions/" + sub_rev["id"]
    assert client.get(link.replace(rev_path, sub_rev_path) + "/cells" + when).status_code == 404
    assert ok(client.get(sub_rev_path + "/matrix"))["rows"] == []
    sub_stage = ok(client.post(sub_rev_path + "/conditions", json={"contract_version": 2, "expected_version": 1,
        "group": "stages", "identity": {"number": "1", "name": "Январь"},
        "values": {**dates, "approved_amount": "4.50"}}), 201)["condition"]
    sub_rate = ok(client.post(sub_rev_path + "/conditions", json={"contract_version": 3, "expected_version": 2,
        "group": "rates", "identity": {"position": "1", "stage_id": sub_stage["stage_id"],
                                       "source_mk_rc_id": rate["condition"]["rc_id"]},
        "values": {**dates, "name": "Работа субподряда", "source_mk_term_id": rate["condition"]["id"],
                   "volume": "2", "tariff": "2.25", "amount": "4.50", "coefficient": "0.9",
                   "method": "DIRECT", "scope_level": "STAGE"}}), 201)["condition"]
    ok(client.post(sub_rev_path + "/conditions", json={"contract_version": 4, "expected_version": 3,
        "group": "allocations", "identity": {"source_mk_rc_id": rate["condition"]["rc_id"],
                                            "sub_rc_id": sub_rate["rc_id"]},
        "values": {**dates, "transfer_method": "FIXED", "role": "QUANTIFIED_TRANSFER", "amount": "2"}}), 201)
    assert ok(client.get(sub_rev_path + "/preview"))["total"] == "4.50"
    ok(client.post(sub_rev_path + "/approve", json={"contract_version": 5, "expected_version": 4, "key": str(uuid4())}))
    assert ok(client.get(path + "/links"))["items"][0]["number"] == "СИНТ-1-1"
    assert ok(client.get(sub_path + "/links"))["items"][0]["number"] == "СИНТ-1"
    sub_view = ok(client.get(sub_rev_path + "/ledger" + when))[0]
    assert sub_view["application"]["amount"] == "4.5"
    assert sub_view["source"]["term"] == rate["condition"]["id"] and not sub_view["columns"]
    source_view = ok(client.get(rev_path + "/ledger" + when + "&term=" + str(rate["condition"]["id"])))[0]
    assert source_view["outgoing"][0]["term"] == sub_rate["id"]
    latest = confirmed["contract_version"]
    amendment_document = ok(client.post(path + "/documents", json={"name": "Изменение объёма", "kind_ref": kind["id"]}), 201)
    amendment_path = path + "/documents/" + amendment_document["id"]
    ok(accept(client, amendment_path, 1, [stage(client, amendment_path, pdf("amend"), "Соглашение.pdf")]))
    amendment_basis = bundle(client, amendment_path)["revisions"][0]
    amendment = ok(client.post(path + "/revisions", json={**revision_body, "contract_version": latest,
        "basis_kind": "AMENDMENT", "document_date": None, "predecessor_id": revision["id"], "effective_from": "2026-02-01",
        "basis_document_id": amendment_document["id"], "basis_document_revision_id": amendment_basis["id"],
        "signed_amount": "13.00"}), 201)["revision"]
    amended_path = path + "/revisions/" + amendment["id"]
    previous_rates = ok(client.get(amended_path + "/conditions/rates/previous"))
    assert {row["id"]: row["values"]["volume"] for row in previous_rates} == {
        rate["condition"]["id"]: "5", cell_rate["id"]: "5.5",
    }
    assert ok(client.get(rev_path + "/conditions/rates/previous")) == []
    ok(client.post(amended_path + "/conditions", json={"contract_version": latest + 1, "expected_version": 1,
        "group": "stages", "values": {**dates, "stage_id": first["condition"]["stage_id"],
            "approved_amount": "13.00", "supersedes_id": first["condition"]["id"]}}), 201)
    ok(client.post(amended_path + "/conditions", json={"contract_version": latest + 2, "expected_version": 2,
        "group": "rates", "values": {**dates, "name": "Новая цена в контракте", "rc_id": rate["condition"]["rc_id"],
            "work_id": work["id"], "unit_id": work["unit_id"], "supersedes_id": rate["condition"]["id"],
            "volume": "3", "tariff": "2.5", "amount": "7.50", "method": "DIRECT", "scope_level": "STAGE"}}), 201)
    ok(client.post(amended_path + "/approve", json={
        "contract_version": latest + 3, "expected_version": 3, "key": str(uuid4()),
    }))
    reopened = ok(client.get(amended_path))
    assert reopened["document_date"] is None and reopened["signed_on"] is None
    assert reopened["state"] == "APPROVED" and reopened["effective_from"] == "2026-02-01"
    assert reopened["basis_document_revision_id"] == amendment_basis["id"]
    rate_path = amended_path + f"/rates/{rate['condition']['rc_id']}/applicability"
    as_of = {"start": "2026-01-01", "end": "2026-02-01"}
    assert ok(client.get(rate_path, params={**as_of, "calculation_date": "2026-01-10"}))[0]["volume"] == "5"
    assert ok(client.get(rate_path, params={**as_of, "calculation_date": "2026-02-10"}))[0]["volume"] == "3"
    assert ok(client.get(sub_rev_path + "/preview"))["total"] == "4.50"


@pytest.mark.parametrize("create_kind", [False, True])
def test_private_import_rolls_back_late_failure_and_replays_identical_manifest(directory, monkeypatch, tmp_path, create_kind):
    from app.arm2.counterparty_models import Counterparty
    from app.arm2.counterparty_rules import LEGAL, PERSON
    from app.arm2.document_kind_models import DocumentKind
    from app.arm2.organization_models import Organization
    from app.models import WorkType

    client, db = directory
    principal_id = db.scalar(select(User.id).where(User.login == "units-admin"))
    customer = ok(client.post("/api/arm2/counterparties", json={
        "name": "Уже существующий заказчик", "type": LEGAL,
        "inn": "0123456789", "ogrn": "0123456789012", "kpp": "012345678",
    }), 201)
    kind = ok(client.post("/api/arm2/document-kinds", json={
        "name": "Основание импорта", "applicable_object_types": ["CONTRACT"], "max_current_documents": None,
    }), 201)
    fake = FakeDisk(tmp_path / "import-disk")
    monkeypatch.setattr(document_file_storage, "storage", lambda: fake)
    monkeypatch.setenv("ARM2_DOCUMENT_DISK_ROOT", "ARM2_TEST/CONTRACTS")
    # Windows has no O_NOFOLLOW. Only this fixture writes to its own fresh temp directory.
    if not hasattr(contract_import.os, "O_NOFOLLOW"):
        monkeypatch.setattr(contract_import.os, "O_NOFOLLOW", 0, raising=False)

    def remove(ref, sha256):
        stored = fake.location(ref)
        assert hashlib.sha256(stored.read_bytes()).hexdigest() == sha256
        stored.unlink()

    fake.trash_exchange_file = remove
    evidence_file = b"synthetic evidence"
    (tmp_path / "source.txt").write_bytes(evidence_file)
    original = pdf("original published during import")
    (tmp_path / "original.pdf").write_bytes(original)
    evidence = {"source": "synthetic", "sheet": "контроль", "row": 1}
    path = tmp_path / "manifest.json"
    manifest = {"format": "CONTRACT-FOUNDATION-01", "target": "arm2-issue101-test",
        "base_sha": contract_import.BASE, "control": [], "unresolved": [],
        "reuse": [{"key": "document-type", "kind": "DOC-KIND", "identifier": kind["id"],
                   "witness": kind["name"], "expected_version": kind["version"], "evidence": evidence}],
        "attachments": [{"key": "file", "file": "original.pdf", "sha256": hashlib.sha256(original).hexdigest(),
                         "evidence": evidence}],
        "sources": [{"key": "synthetic", "file": "source.txt", "sha256": hashlib.sha256(evidence_file).hexdigest()}],
        "actions": [
            {"key": "customer", "action": "counterparty", "evidence": evidence,
             "values": {"name": "Другое написание имени заказчика", "type": LEGAL,
                        "inn": "0123456789", "ogrn": "0123456789012", "kpp": "012345678"}},
            {"key": "own-party", "action": "organization", "evidence": evidence,
             "values": {"name": "Собственная организация", "legal_form": "ИП",
                        "inn": "098765432101", "ogrn": "098765432109876"}},
            {"key": "subcontractor", "action": "counterparty", "evidence": evidence,
             "values": {"name": "ИП Тестовый", "type": PERSON, "legal_form": "ИП",
                        "last_name": "Тестовый", "first_name": "Иван",
                        "inn": "012345678901", "ogrn": "012345678901234"}},
            {"key": "metka", "action": "metka-work-type", "evidence": evidence,
             "classifier_evidence": {**evidence, "sheet": "индексы классов"},
             "values": {"source_number": 31, "code": "TEST_WORK", "name": "Тестовый вид работ",
                        "filename_label": "Архивное название", "model_index": 7, "sort_order": 3,
                        "source_version": 2}},
            {"key": "work", "action": "work", "evidence": evidence, "values": {"name": "Уборка"},
             "references": {"metka_work_type_id": {"ref": "metka"}}},
            {"key": "contract", "action": "contract", "evidence": evidence,
             "values": {"kind": "MK", "name": "Синтетический договор", "number": "С-1"},
             "references": {"customer_cp_id": {"ref": "customer"}, "contractor_org_id": {"ref": "own-party"}}},
            {"key": "signed-file", "action": "document", "parent": "contract", "evidence": evidence,
             "values": {"name": "Подписанный договор"}, "attachments": ["file"],
             "references": {"kind_id": {"ref": "document-type"}}},
            {"key": "error", "action": "contract", "evidence": evidence,
             "values": {"kind": "MK", "name": "Дубликат", "number": "С-1"}},
        ]}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    target = {"project": "arm2-issue101-test", "image_sha": "1" * 40, "expected_sha": "1" * 40}
    if create_kind:
        manifest["reuse"] = []
        manifest["actions"].insert(6, {"key": "document-type", "action": "contract-basis-kind", "evidence": evidence})
    count_kinds = select(func.count()).select_from(DocumentKind)
    before_kinds = db.scalar(count_kinds)
    metka = manifest["actions"][3]
    classifier_evidence = metka.pop("classifier_evidence")
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ManifestError, match="Манифест не соответствует"):
        contract_import.dry_run(path)
    metka["classifier_evidence"] = classifier_evidence
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert contract_import.dry_run(path)["actions"]["metka-work-type"] == 1
    with pytest.raises(ManifestError, match="целевой контур"):
        contract_import.apply_manifest(db, path, principal_id, **target)
    monkeypatch.setattr(contract_import, "_scope", lambda *args, **kwargs: None)
    manifest["actions"][0]["values"]["kpp"] = "987654321"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ManifestError, match="расхождение реквизитов"):
        contract_import.apply_manifest(db, path, principal_id, **target)
    manifest["actions"][0]["values"]["kpp"] = "012345678"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ManifestError, match="Номер договора"):
        contract_import.apply_manifest(db, path, principal_id, **target)
    models = (Work, Contract, ContractImportReceipt, DocumentFile)
    assert [db.scalar(select(func.count()).select_from(cls)) for cls in models] == [0, 0, 0, 0]
    assert len(fake.uploads) == 1
    assert not list(fake.path.iterdir())
    assert not list(tmp_path.glob(".*.contract-upload-ledger"))
    assert db.scalar(select(func.count()).select_from(Counterparty)) == 1
    assert db.scalar(select(func.count()).select_from(Organization)) == 0
    assert db.get(WorkType, 31) is None
    assert db.scalar(count_kinds) == before_kinds
    manifest["actions"].pop()
    path.write_text(json.dumps(manifest), encoding="utf-8")
    result = contract_import.apply_manifest(db, path, principal_id, **target)
    repeat = contract_import.apply_manifest(db, path, principal_id, **target)
    assert not result["replayed"] and repeat["replayed"]
    assert result["map"] == repeat["map"]
    assert db.scalar(count_kinds) == before_kinds + int(create_kind)
    if create_kind:
        created = db.get(DocumentKind, result["map"]["document-type"]["id"])
        assert created.applicable_object_types == ["CONTRACT"]
        assert created.name == "Основание договора"
    assert result["map"]["customer"] == {"id": customer["id"], "reused": True}
    assert db.get(Counterparty, customer["id"]).name == customer["name"]
    assert db.get(Counterparty, result["map"]["subcontractor"]["id"]).inn == "012345678901"
    assert db.get(Organization, result["map"]["own-party"]["id"]).ogrn == "098765432109876"
    contract = db.get(Contract, result["map"]["contract"]["id"])
    assert contract.customer_cp_id == customer["id"]
    assert contract.contractor_org_id == result["map"]["own-party"]["id"]
    linked_work = db.get(Work, result["map"]["work"]["id"])
    assert linked_work.metka_work_type_id == 31
    assert (db.get(WorkType, 31).model_index, db.get(WorkType, 31).version) == (7, 2)
    made_after_import = ok(client.post("/api/work-types", json={"name": "После импорта", "sort_order": 1}), 201)
    assert made_after_import["id"] > 31
    assert [db.scalar(select(func.count()).select_from(cls)) for cls in models] == [1, 1, 1, 1]
    assert len(fake.uploads) == 2
    item = db.scalar(select(DocumentFile))
    assert fake.location(item.storage_ref).read_bytes() == original


def test_common_delete_protects_withdrawn_links_but_allows_never_linked_work(directory):
    client, _ = directory
    parent = ok(client.post(WORKS, json={"name": "Прежний родитель"}), 201)
    child = ok(client.post(WORKS, json={"name": "Подчинённый вид", "parent_id": parent["id"]}), 201)
    free = ok(client.post(WORKS, json={"name": "Отдельный вид"}), 201)
    ok(client.put(f"{WORKS}/{child['id']}", json={"name": child["name"], "expected_version": 1, "parent_id": None}))
    targets = [("WORK", row["id"]) for row in (parent, child, free)]
    for kind, identifier in targets:
        mark(client, kind, identifier)
    combined = preview(client, *targets)
    assert not combined["can_execute"]
    assert execute(client, combined["id"]).status_code == 409
    single = preview(client, targets[-1])
    assert single["can_execute"]
    ok(execute(client, single["id"]))
    assert client.get(f"{WORKS}/{free['id']}").status_code == 404
    assert ok(client.get(f"{WORKS}/{parent['id']}"))["name"] == parent["name"]


def test_matrix_uses_appendix_columns_for_distinct_sites_of_one_territory():
    from types import SimpleNamespace

    from app.arm2.contract_matrix import _appendix_order

    first, second = [SimpleNamespace(id=i, territory_id="shared", source_locator=f"register!{i}") for i in (1, 2)]
    entries = [SimpleNamespace(area_id=1, source_locator="sheet!AA2"),
               SimpleNamespace(area_id=2, source_locator="sheet!Z2")]
    assert _appendix_order([first, second], entries) == [second, first]
    assert _appendix_order([second, first], entries[:1]) == [first, second]
