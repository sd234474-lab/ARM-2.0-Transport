from datetime import UTC, date, datetime
from fractions import Fraction
from types import SimpleNamespace

import pytest

from app.arm2 import contract_terms
from app.arm2.contract_calc import (
    CalculationError,
    Condition,
    Method,
    Operand,
    Period,
    Rate,
    Term,
    Transfer,
    applicable,
    applicable_period,
    distribute,
    distribute_money,
    evaluate,
    exact,
    half_up,
    remaining,
    subcontract_price,
)
from app.arm2.contract_terms import physical_operands


def test_decimal_rounding_and_prices_match_source_examples():
    basis = exact("251687.34")
    rate = exact("1.29")
    assert basis * Fraction(5, 1) * rate == exact("1623383.3430")
    assert basis * Fraction(30, 1) * rate == exact("9740300.0580")
    assert half_up(exact("111605.039"), 2) == exact("111605.04")
    assert half_up(exact("-0.005"), 2) == exact("-0.01")
    proposal, tariff, amount = subcontract_price(rate, exact("0.90"), exact("45070.935"))
    assert proposal == tariff == exact("1.16")
    assert amount == exact("52282.28")
    assert subcontract_price(exact("2"), exact("0.90"), exact("45070.935"), tariff) == (
        exact("1.8"), exact("1.16"), amount,
    )
    for unsafe in (float("nan"), 1.29, "Infinity", "1e1000"):
        with pytest.raises(CalculationError):
            exact(unsafe)


def test_missing_area_blocks_aggregate_but_confirmed_zero_is_exact():
    ops = {"surface": SimpleNamespace(contract_id="contract", unit_id="m2")}
    available = SimpleNamespace(op_id="surface", area_id="north", value=Fraction(5))
    absent = SimpleNamespace(op_id="surface", area_id="south", value=None)
    operands = physical_operands(ops, [available, absent])
    assert operands == {("surface", "north"): Operand("contract", "m2", Fraction(5))}
    available.printed_total = Fraction(6)
    assert ("surface", None) not in physical_operands(ops, [available, absent])
    available.printed_total = Fraction(5)
    partial = physical_operands(ops, [available, absent])
    assert partial[("surface", None)].value == Fraction(5)
    assert ("surface", "south") not in partial
    absent.value = Fraction(0)
    verified = physical_operands(ops, [available, absent])
    assert verified[("surface", None)].value == Fraction(5)
    assert verified[("surface", "south")].value == Fraction(0)


def test_applies_explicit_partial_replacement_and_preserves_known_at_view():
    first = date(2026, 10, 16)
    boundary = date(2026, 12, 1)
    old = Condition("old", "work", None, Period(first, None), first, datetime(2026, 10, 16, tzinfo=UTC), "base")
    new = Condition("new", "work", "embankment", Period(boundary, None), boundary,
                    datetime(2026, 12, 28, tzinfo=UTC), "amendment", supersedes="old")
    rows = [old, new]
    assert applicable(rows, "work", boundary, boundary, area="embankment") == new
    assert applicable(rows, "work", boundary, boundary, area="other") == old
    assert applicable(rows, "work", first, boundary, area="embankment") == old
    assert applicable(rows, "work", boundary, boundary, area="embankment",
                      known_at=datetime(2026, 12, 15, tzinfo=UTC)) == old
    assert applicable(rows, "work", boundary, boundary, area="embankment", basis="base") == old
    conflict = Condition("conflict", "work", "embankment", new.period, boundary, new.approved_at, "conflict")
    with pytest.raises(CalculationError, match="ровно одно"):
        applicable([*rows, conflict], "work", boundary, boundary, area="embankment")
    end = date(2027, 1, 1)
    window = Period(first, end)
    assert applicable_period(rows, "work", window, boundary, area="embankment") == (
        (Period(first, boundary), old), (Period(boundary, end), new),
    )
    assert applicable_period(rows, "work", window, boundary, area="other") == ((window, old),)


def test_calculation_graph_orders_dependencies_and_rejects_bad_edges():
    factor, tariff = exact("0.5"), exact("2.3")
    op = Operand("mk", "m2", exact("188050.056"))
    snow = Rate("snow", "mk", "m3", Method.WEIGHTED_SUM_OP, tariff,
                terms=(Term("OP", "surface", factor),))
    part = Rate("part", "mk", "m3", Method.DIRECT, tariff, direct=exact("9000"))
    remainder = Rate("remaining", "mk", "m3", Method.RESIDUAL_RC, tariff,
                     terms=(Term("RC", "snow"), Term("RC", "part")), volume_scale=2, money_scale=2)
    result = evaluate([remainder, part, snow], {("surface", None): op})
    assert result["snow"].volume == exact("94025.028")
    assert result["remaining"].volume == exact("85025.03")
    with pytest.raises(CalculationError, match="другому договору"):
        evaluate([snow], {("surface", None): Operand("foreign", "m2", op.value)})
    loop = Rate("part", "mk", "m3", Method.PROPORTIONAL_STAGE, tariff,
                terms=(Term("RC", "remaining"),), proportion=Fraction(1, 2))
    with pytest.raises(CalculationError, match="цикл"):
        evaluate([remainder, loop, snow], {("surface", None): op})


def test_two_stage_weighted_base_uses_previous_calculation(monkeypatch):
    first, change, end = date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)
    now = datetime(2026, 3, 1, tzinfo=UTC)
    mk = SimpleNamespace(id="mk", kind="MK", service_from=first, service_to=date(2026, 2, 28))
    rev = SimpleNamespace(id="rev", effective_from=first, approved_at=None, basis_document_revision_id="basis")

    def record(key, start, stop, **fields):
        return SimpleNamespace(id=key, valid_from=start, valid_to=stop, supersedes_id=None, **fields)

    stages = [record(1, first, change, stage_id="jan", approved_amount="3.33"),
              record(2, change, end, stage_id="feb", approved_amount="6.67")]
    common = dict(unit_id="m3", contract_id="mk", area_id=None, basis=None, tariff=1, multiplicity=None,
                  base_scale=2, volume_scale=None, money_scale=None, rounding_delta=None)
    rates = [record(3, first, change, rc_id="part", method="PROPORTIONAL_STAGE", volume="3.33", amount="3.33",
                    proportion_numerator=1, proportion_denominator=3, **common),
             record(4, change, end, rc_id="rest", method="RESIDUAL_RC", volume="6.67", amount="6.67",
                    proportion_numerator=None, proportion_denominator=None, **common)]
    quantities = [record(5, first, end, op_id="a", area_id="x", value=8),
                  record(6, first, end, op_id="b", area_id="x", value=12)]
    rows = {"stages": stages, "rates": rates, "quantities": quantities}
    monkeypatch.setattr(contract_terms, "timeline", lambda *_: {
        name: [(row, rev) for row in group] for name, group in rows.items()
    })

    def inputs(stage, rc, term_id):
        yield [SimpleNamespace(id=rc, stage_id=stage)]
        yield [SimpleNamespace(id=key, contract_id="mk", unit_id="m2") for key in ("a", "b")]
        terms = [SimpleNamespace(terms_id=term_id, op_id=key, rc_id=None, area_id=None,
                                 numerator=1, denominator=2) for key in ("a", "b")]
        if stage == "feb":
            terms.append(SimpleNamespace(terms_id=term_id, op_id=None, rc_id="part", area_id=None,
                                         numerator=1, denominator=1))
        yield terms

    def preview():
        batches = iter([*inputs("jan", "part", 3), *inputs("feb", "rest", 4)])
        db = SimpleNamespace(scalars=lambda _: next(batches))
        return contract_terms.preview_revision(db, mk, rev, now=now, include_details=True)

    result = preview()
    assert result["total"] == 10
    assert result["stages"] == {"jan": exact("3.33"), "feb": exact("6.67")}
    rates[0].proportion_numerator = None
    with pytest.raises(CalculationError, match="долю этапа"):
        preview()


def test_seasonal_terms_do_not_repeat_year_round_amount(monkeypatch):
    first, change, end = date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)
    mk = SimpleNamespace(id="mk", kind="MK", service_from=first, service_to=date(2026, 2, 28))
    rev = SimpleNamespace(id="r", effective_from=first, approved_at=None, basis_document_revision_id="basis")
    stage = SimpleNamespace(id=1, stage_id="s", valid_from=first, valid_to=end, supersedes_id=None, approved_amount=6)
    rates = [SimpleNamespace(id=i, rc_id=str(i), area_id=None, valid_from=a, valid_to=b, supersedes_id=None,
                             unit_id="u", volume=i, tariff=1, amount=i, rounding_delta=None, basis=None)
             for i, (a, b) in enumerate(((first, end), (first, change), (change, end)), 1)]
    monkeypatch.setattr(contract_terms, "timeline", lambda *_: {
        "stages": [(stage, rev)], "rates": [(row, rev) for row in rates], "quantities": []
    })
    monkeypatch.setattr(contract_terms, "_selected_municipal", lambda db, terms, *args, **kw: (
        {r.id: SimpleNamespace(volume=exact(r.volume)) for r in terms}, {r.id: exact(r.amount) for r in terms}))
    db = SimpleNamespace(scalars=lambda _: [SimpleNamespace(id=r.rc_id, stage_id="s") for r in rates])
    assert contract_terms.preview_revision(db, mk, rev, now=datetime.now(UTC))["total"] == 6
    stage.approved_amount = 7
    with pytest.raises(ValueError, match="стоимости этапа"):
        contract_terms.preview_revision(db, mk, rev, now=datetime.now(UTC))


def test_geographic_projection_rounds_once_then_subcontract_rounds_its_own_basis():
    source = SimpleNamespace(scope_level="CELL", area_id=None, volume="15.05", base_scale=2,
                             volume_scale=None, multiplicity=5)
    op = SimpleNamespace(rc_id=None, op_id="a", area_id=None, numerator=1, denominator=2)
    rows = [SimpleNamespace(op_id="a", area_id=area, value=value)
            for area, value in (("x", "2.008"), ("y", "4.004"), ("z", None), ("w", 0))]
    areas = {"x", "y", "z", "w"}
    projected = contract_terms._area_volumes(source, [op], rows, areas)
    assert sum(projected.values()) == exact("15.05")
    assert projected["x"] == exact("15.05") * Fraction(2008, 6012)
    assert "z" not in projected and projected["w"] == 0
    sub = SimpleNamespace(multiplicity=5, base_scale=2, volume_scale=None, basis="1.01")
    assert contract_terms._signed_assignment(sub, projected["x"]) == exact("5.05")
    with pytest.raises(ValueError, match="применимость"):
        contract_terms._area_volumes(source, [op], rows[:-1], areas)
    source.scope_level = "STAGE"
    with pytest.raises(ValueError, match="территориальной"):
        contract_terms._area_volumes(source, [op], rows, areas)


def test_stage_limit_and_access_do_not_double_count_transfers():
    day = date(2026, 12, 1)
    period = Period(day, None)
    transfer = Transfer("drains", None, period, "SHARE", Fraction(3, 10))
    access = Transfer("drains", "area", period, "FULL", access_only=True)
    assert remaining(Fraction(5), [transfer, access], "drains", None, day) == Fraction(7, 2)
    overlap = Transfer("drains", None, period, "FIXED", Fraction(4))
    with pytest.raises(CalculationError, match="превышает"):
        remaining(Fraction(5), [transfer, overlap], "drains", None, day)
    other_scope = Transfer("drains", "area", period, "FULL")
    with pytest.raises(CalculationError, match="Пересекаются"):
        remaining(Fraction(5), [transfer, other_scope], "drains", None, day)


def test_cell_distribution_balances_exact_shares_and_preserves_unknown_remainder():
    basis = exact("69645.024")
    equal, residue = distribute(basis, {str(index): Fraction(0) for index in range(7)}, "EVEN", True)
    assert residue == 0 and sum(equal.values()) == basis
    refined, residue = distribute(basis, {"a": Fraction(1, 2), "b": Fraction(0), "c": Fraction(1, 2)}, "SHARES", True)
    assert refined["b"] == 0 and residue == 0
    partial, residue = distribute(basis, {"a": Fraction(1, 3)}, "SHARES", False)
    assert partial["a"] == basis / 3 and residue == 2 * basis / 3
    partial, residue = distribute(basis, {"a": Fraction(0)}, "EVEN", False, eligible_cells=3)
    assert partial["a"] == basis / 3 and residue == 2 * basis / 3
    with pytest.raises(CalculationError):
        distribute(basis, {"a": Fraction(1, 3)}, "SHARES", True)


def test_money_residue_applies_only_at_last_explicit_area_with_evidence():
    amounts = [("north", exact("1.005")), ("south", exact("2.005"))]
    result = distribute_money(amounts, exact("3.01"), last_area="south", delta=exact("-0.01"),
                              explanation="Исходник, построчное округление до копеек")
    assert [row.amount for row in result] == [exact("1.01"), exact("2.00")]
    assert [row.delta for row in result] == [0, exact("-0.01")]
    with pytest.raises(CalculationError, match="последнюю"):
        distribute_money(amounts, exact("3.01"), last_area="north", delta=exact("-0.01"), explanation="Подтверждено")
    with pytest.raises(CalculationError, match="до распределения"):
        distribute_money(amounts, exact("3.00"), last_area="south", delta=exact("-0.02"), explanation="Существенная ошибка")


def test_withdrawal_only_changes_selected_assignment_from_effective_day():
    start, boundary = date(2026, 10, 16), date(2026, 12, 1)
    now = datetime(2026, 12, 29, tzinfo=UTC)
    old = Condition("old", "transfer", "area", Period(start, None), start, now, "contract")
    new = Condition("end", "transfer", "area", Period(boundary, None), boundary, now.replace(day=30), "ds", "old")
    original = SimpleNamespace(withdrawal_reason=None)
    rows = [(original, old), (SimpleNamespace(withdrawal_reason="DS"), new)]
    assert contract_terms._pick(rows, start, boundary) == [original]
    assert contract_terms._pick(rows, boundary, start) == [original]
    assert contract_terms._pick(rows, boundary, boundary) == []


def test_separate_contract_areas_of_same_territory_do_not_supersede_each_other():
    from app.arm2.contract_cells import _same_scope

    db = SimpleNamespace(execute=lambda query: SimpleNamespace(all=lambda: [("q1", "a"), ("q2", "b")]))
    first = SimpleNamespace(id="v1", basis_ids=["q1"], valid_from=date(2026, 10, 16), valid_to=None)
    second = SimpleNamespace(id="v2", basis_ids=["q2"], supersedes_id=None,
                             valid_from=first.valid_from, valid_to=None)
    assert _same_scope(db, [first], second) == []
    second.supersedes_id = first.id
    with pytest.raises(ValueError, match="несовместимый состав"):
        _same_scope(db, [first], second)
    second.supersedes_id = None
    second.basis_ids.append("q1")
    with pytest.raises(ValueError, match="несовместимый состав"):
        _same_scope(db, [first], second)
