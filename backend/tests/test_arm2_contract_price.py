from fractions import Fraction as F
from types import SimpleNamespace

import pytest

from app.arm2.contract_price import balance, cell_base, compare, estimate


@pytest.mark.parametrize(
    ("fraction", "expected", "last"),
    [("124", "0.01", "300.13"), ("126", "-0.01", "300.12"), ("120", "0", "300.12")],
)
def test_money_proof(fraction, expected, last):
    rows = [(str(i), F(f"{i}00.{fraction}")) for i in range(1, 4)]
    check = balance(rows, sum(v for _, v in rows))
    assert check["possible"] and check["delta"] == expected
    assert check["final"] == last and check["target"] == "3"
    assert not balance(rows, "601")["possible"]
    assert balance(rows, None) is None


def test_physical_split_then_apply_rate_once():
    terms = [
        SimpleNamespace(rc_id=None, op_id=i, numerator=1, denominator=i + 1, area_id=None) for i in range(2)
    ]
    parts = [cell_base(terms, {0: F(13, 3), 1: F(x)}, "a") for x in (0, 0, 12)]
    assert sum(parts) == 19
    assert estimate(19, parts[0] + parts[2], 3, F(2))["cost"] == "88"
    assert estimate(0, F(), 1, F(1))["percent"] is None
    assert compare(F(0), None)["delta"] is None
    assert compare(F(0), "0")["delta"] == "0"
