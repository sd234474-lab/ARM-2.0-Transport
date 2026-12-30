from datetime import UTC, date, datetime
from fractions import Fraction
from types import SimpleNamespace

import pytest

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
