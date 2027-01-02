"""Exact arithmetic and applicability rules for contractual obligations."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction


class CalculationError(ValueError):
    pass


def exact(value: str | Decimal | int | Fraction) -> Fraction:
    if isinstance(value, Fraction):
        return value
    if type(value) is int:
        return Fraction(value)
    if not isinstance(value, (str, Decimal)):
        raise CalculationError("Введите точное число")
    try:
        number = Decimal(value)
        if not number.is_finite() or abs(number.adjusted()) > 100 or abs(number.as_tuple().exponent) > 100:
            raise ValueError
        return Fraction(number)
    except (ArithmeticError, ValueError):
        raise CalculationError("Недопустимый формат или точность числа") from None


def half_up(value: Fraction, places: int | None) -> Fraction:
    if places is None:
        return value
    if type(places) is not int or not 0 <= places <= 18:
        raise CalculationError("Недопустимая точность округления")
    scaled = abs(value) * 10**places
    integer, remainder = divmod(scaled.numerator, scaled.denominator)
    rounded = Fraction(integer + (2 * remainder >= scaled.denominator), 10**places)
    return -rounded if value < 0 else rounded


@dataclass(frozen=True)
class Period:
    start: date
    end: date | None

    def __post_init__(self):
        if self.end is not None and self.end <= self.start:
            raise CalculationError("Конец периода должен быть позже начала")

    def contains(self, day: date) -> bool:
        return self.start <= day and (self.end is None or day < self.end)

    def covers(self, other: "Period") -> bool:
        return self.start <= other.start and (self.end is None or other.end is not None and other.end <= self.end)


@dataclass(frozen=True)
class Condition:
    id: str
    obligation: str
    area: str | None
    period: Period
    effective_from: date
    approved_at: datetime
    basis: str
    supersedes: str | None = None


def applicable(
    rows: list[Condition], obligation: str, day: date, calculation_date: date, *,
    area: str | None = None, known_at: datetime | None = None, basis: str | None = None,
) -> Condition:
    all_rows = [row for row in rows if row.obligation == obligation]
    if len(all_rows) != len({row.id for row in all_rows}):
        raise CalculationError("В редакциях повторяется условие")
    by_id = {row.id: row for row in all_rows}
    for row in all_rows:
        if row.supersedes is None:
            continue
        predecessor = by_id.get(row.supersedes)
        if (predecessor is None or predecessor.approved_at >= row.approved_at
                or predecessor.area is not None and predecessor.area != row.area
                or not predecessor.period.covers(row.period)):
            raise CalculationError("Границы замены условия выходят за подтверждённое основание")
    active = [
        row for row in all_rows if row.period.contains(day)
        and (row.area is None or row.area == area) and row.effective_from <= calculation_date
        and (known_at is None or row.approved_at <= known_at)
    ]
    if basis is not None:
        active = [row for row in active if row.basis == basis]
    replaced = {row.supersedes for row in active}
    candidates = [row for row in active if row.id not in replaced]
    if len(candidates) != 1:
        raise CalculationError("Для даты и области должно применяться ровно одно условие")
    return candidates[0]


def applicable_period(
    rows: list[Condition], obligation: str, period: Period, calculation_date: date, *,
    area: str | None = None, known_at: datetime | None = None, basis: str | None = None,
) -> tuple[tuple[Period, Condition], ...]:
    """Partition an execution period where the selected condition actually changes."""
    starts = {period.start}
    for row in rows:
        if (row.obligation != obligation or row.area not in (None, area)
                or row.effective_from > calculation_date or (known_at is not None and row.approved_at > known_at)):
            continue
        starts.update(
            bound for bound in (row.period.start, row.period.end)
            if bound is not None and period.contains(bound)
        )
    boundaries = sorted(starts)
    segments: list[tuple[Period, Condition]] = []
    for start, end in zip(boundaries, [*boundaries[1:], period.end], strict=True):
        condition = applicable(rows, obligation, start, calculation_date, area=area, known_at=known_at, basis=basis)
        if segments and condition == segments[-1][1]:
            start = segments.pop()[0].start
        segments.append((Period(start, end), condition))
    return tuple(segments)


class Method(StrEnum):
    SINGLE_OP = "SINGLE_OP"
    SUM_OP = "SUM_OP"
    WEIGHTED_SUM_OP = "WEIGHTED_SUM_OP"
    AREA_OP = "AREA_OP"
    DIRECT = "DIRECT"
    PROPORTIONAL_STAGE = "PROPORTIONAL_STAGE"
    RESIDUAL_RC = "RESIDUAL_RC"


@dataclass(frozen=True)
class Term:
    kind: str
    identifier: str
    factor: Fraction = Fraction(1)
    area: str | None = None


@dataclass(frozen=True)
class Operand:
    contract: str
    unit: str
    value: Fraction


@dataclass(frozen=True)
class Rate:
    id: str
    contract: str
    unit: str
    method: Method
    tariff: Fraction
    terms: tuple[Term, ...] = ()
    direct: Fraction | None = None
    proportion: Fraction | None = None
    multiplicity: Fraction = Fraction(1)
    base_scale: int | None = None
    volume_scale: int | None = None
    money_scale: int | None = None
    area: str | None = None


@dataclass(frozen=True)
class Result:
    base: Fraction
    volume: Fraction
    amount: Fraction
    inputs: tuple[Fraction, ...] = ()
    raw_base: Fraction | None = None


@dataclass(frozen=True)
class RoundedArea:
    area: str
    computed: Fraction
    delta: Fraction

    @property
    def amount(self):
        return self.computed + self.delta


def distribute_money(areas: list[tuple[str, Fraction]], expected: Fraction, *, last_area: str | None,
                     delta: Fraction | None, explanation: str | None) -> tuple[RoundedArea, ...]:
    """Reconcile the difference caused solely by rounding independent area amounts to cents."""
    identifiers = [area for area, _ in areas]
    if not areas or len(set(identifiers)) != len(identifiers) or any(amount < 0 for _, amount in areas):
        raise CalculationError("Проверьте состав и стоимость территорий расчётной строки")
    total = half_up(sum((amount for _, amount in areas), Fraction(0)), 2)
    if total != expected:
        raise CalculationError("Итог из документа расходится с расчётом до распределения округления")
    rounded = [(area, half_up(amount, 2)) for area, amount in areas]
    required = total - sum((amount for _, amount in rounded), Fraction(0))
    if required:
        if delta != required or last_area != identifiers[-1] or not explanation or not explanation.strip():
            raise CalculationError("Укажите подтверждённую разницу округления и последнюю применимую территорию")
    elif delta not in (0, None):
        raise CalculationError("Для этого набора округление не создаёт разницы")
    result = tuple(RoundedArea(area, amount, required if area == last_area else Fraction(0))
                   for area, amount in rounded)
    if any(item.amount < 0 for item in result):
        raise CalculationError("Разница округления превышает стоимость последней территории")
    return result


def evaluate(rates: list[Rate], operands: dict[tuple[str, str | None], Operand], *, errors=None) -> dict[str, Result]:
    """Evaluate the approved graph against operands resolved for the requested period."""
    pending = {row.id: row for row in rates}
    if len(pending) != len(rates):
        raise CalculationError("Повторяется расчётная строка")
    visiting: set[str] = set()
    results: dict[str, Result] = {}

    def visit(identifier: str) -> Result:
        if identifier in visiting:
            raise CalculationError("Обнаружен цикл расчётных строк")
        if identifier in results:
            return results[identifier]
        row = pending[identifier]
        visiting.add(identifier)
        items = []
        for term in row.terms:
            if term.factor <= 0 or (row.area and term.area not in (None, row.area)):
                raise CalculationError("Коэффициент или область операнда недопустимы")
            if term.kind == "OP":
                key = (term.identifier, term.area if term.area is not None else row.area)
                operand = operands.get(key)
                if operand is None:
                    raise CalculationError("Нет подтверждённого физического показателя")
                contract, unit, value = operand.contract, operand.unit, operand.value
            elif term.kind == "RC" and row.method in {Method.PROPORTIONAL_STAGE, Method.RESIDUAL_RC}:
                source = pending.get(term.identifier)
                if source is None or source.contract != row.contract or source.area not in (None, row.area):
                    raise CalculationError("Расчётная строка не относится к договору или области")
                contract, unit, value = source.contract, source.unit, visit(source.id).volume
            else:
                raise CalculationError("Недопустимый вид операнда для способа расчёта")
            if contract != row.contract or (unit != row.unit and (term.kind != "OP" or term.factor == 1)):
                raise CalculationError("Операнд относится к другому договору или требует коэффициента преобразования")
            items.append(value * term.factor)

        if row.method == Method.DIRECT:
            if items or row.direct is None:
                raise CalculationError("Для прямого расчёта укажите исходный объём")
            base = row.direct
        elif row.method in {Method.SINGLE_OP, Method.AREA_OP}:
            if len(items) != 1 or (row.method == Method.AREA_OP and row.area is None):
                raise CalculationError("Требуется один применимый физический показатель")
            base = items[0]
        elif row.method in {Method.SUM_OP, Method.WEIGHTED_SUM_OP}:
            if not items or (row.method == Method.SUM_OP and any(term.factor != 1 for term in row.terms)):
                raise CalculationError("Проверьте состав суммы и коэффициенты")
            base = sum(items, Fraction(0))
        elif row.method == Method.PROPORTIONAL_STAGE:
            if (not items or row.proportion is None or not 0 < row.proportion <= 1
                    or (len(items) > 1 and any(t.kind != "OP" for t in row.terms))):
                raise CalculationError("Укажите подтверждённую базу и долю этапа")
            base = sum(items, Fraction(0)) * row.proportion
        elif row.method == Method.RESIDUAL_RC:
            # A derived physical base is a sum of weighted OPs. Only RCs
            # following that base represent quantities used in other rows.
            split = next((i for i, t in enumerate(row.terms) if t.kind == "RC"), len(items)) or 1
            if len(items) <= split or any(t.kind != "RC" for t in row.terms[split:]):
                raise CalculationError("Укажите базу и использованный объём")
            base = sum(items[:split], Fraction(0)) - sum(items[split:])
        else:
            raise CalculationError("Неизвестный способ расчёта")
        if base < 0 or row.tariff < 0 or row.multiplicity <= 0:
            raise CalculationError("Проверьте объём, тариф и кратность")
        raw_base = base
        base = half_up(base, row.base_scale)
        volume = half_up(base * row.multiplicity, row.volume_scale)
        result = Result(base, volume, half_up(volume * row.tariff, row.money_scale), tuple(items), raw_base)
        results[identifier] = result
        visiting.remove(identifier)
        return result

    for identifier in pending:
        try:
            visit(identifier)
        except CalculationError as exc:
            if errors is None:
                raise
            errors[identifier] = str(exc)
            visiting.clear()
    return results


def subcontract_price(source_tariff: Fraction, coefficient: Fraction, volume: Fraction,
                      approved_tariff: Fraction | None = None) -> tuple[Fraction, Fraction, Fraction]:
    if source_tariff < 0 or coefficient <= 0 or volume < 0 or (approved_tariff is not None and approved_tariff < 0):
        raise CalculationError("Проверьте объём, тариф и коэффициент субподряда")
    proposal = half_up(source_tariff * coefficient, 2)
    tariff = proposal if approved_tariff is None else approved_tariff
    return proposal, tariff, half_up(volume * tariff, 2)


@dataclass(frozen=True)
class Transfer:
    obligation: str
    area: str | None
    period: Period
    method: str
    amount: Fraction | None = None
    access_only: bool = False


def remaining(available: Fraction, transfers: list[Transfer], obligation: str, area: str | None, day: date) -> Fraction:
    if available < 0:
        raise CalculationError("Объём обязательства не может быть отрицательным")
    current = [row for row in transfers if row.obligation == obligation and not row.access_only and row.period.contains(day)]
    if {row.area is None for row in current} == {True, False}:
        raise CalculationError("Пересекаются передачи по этапу и по территории")
    selected = [row for row in current if row.area == area]
    used = Fraction(0)
    for row in selected:
        if row.method == "FULL" and row.amount is None and len(selected) == 1:
            used += available
        elif row.method == "SHARE" and row.amount is not None and 0 < row.amount <= 1:
            used += available * row.amount
        elif row.method == "FIXED" and row.amount is not None and row.amount >= 0:
            used += row.amount
        else:
            raise CalculationError("Способ передачи несовместим с распределением")
    if used > available:
        raise CalculationError("Переданный объём превышает доступный")
    return available - used


def distribute(
    basis: Fraction, items: dict[str, Fraction], method: str, complete: bool, *, eligible_cells: int | None = None,
) -> tuple[dict[str, Fraction], Fraction]:
    if basis < 0 or not items or any(value < 0 for value in items.values()):
        raise CalculationError("Проверьте объём и состав распределения")
    if method == "EVEN":
        if any(items.values()):
            raise CalculationError("При равных долях индивидуальные объёмы не задаются")
        total = len(items) if complete and eligible_cells is None else eligible_cells
        if total is None or total < len(items) or (complete and total != len(items)):
            raise CalculationError("Укажите подтверждённое количество клеток для равных долей")
        output = dict.fromkeys(items, basis / total)
    elif method == "SHARES":
        output = {key: value * basis for key, value in items.items()}
        if sum(items.values()) > 1 or (complete and sum(items.values()) != 1):
            raise CalculationError("Сумма долей не соответствует охвату")
    elif method == "PHYSICAL":
        output = dict(items)
    else:
        raise CalculationError("Неизвестный способ распределения")
    remainder = basis - sum(output.values())
    if remainder < 0 or (complete and remainder):
        raise CalculationError("Сумма клеток не соответствует исходному объёму")
    return output, remainder
