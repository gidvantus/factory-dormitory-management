"""Безопасный расчёт формул: арифметика и ссылки [Название строки] за тот же день."""

import ast
import json
import re
from collections.abc import Callable
from decimal import Decimal
from functools import lru_cache


class FormulaError(ValueError):
    pass


class DivisionByZero(FormulaError):
    def __init__(self, *, empty_inputs: bool) -> None:
        super().__init__("Деление на ноль")
        self.empty_inputs = empty_inputs


@lru_cache(maxsize=2048)
def compile_formula(formula: str) -> tuple[ast.Expression, frozenset[str]]:
    """Разобрать формулу один раз на процесс: она одинакова во всех общежитиях.

    Результат неизменяем (`frozenset` ссылок), поэтому общий кэш безопасен:
    `read_report` компилирует строку на каждое общежитие, и без кэша одна и та
    же формула разбиралась 9 раз за запрос (#291).
    """
    if not formula.startswith("=") or len(formula) > 1000:
        raise FormulaError("Формула должна начинаться с = и быть не длиннее 1000 символов")
    source = re.sub(
        r"\[([^\[\]]+)\]",
        lambda match: f"ref({json.dumps(match.group(1), ensure_ascii=False)})",
        formula[1:],
    )
    try:
        tree = ast.parse(source, mode="eval")
    except (SyntaxError, RecursionError) as exc:
        raise FormulaError("Проверьте синтаксис формулы") from exc
    references: set[str] = set()

    def check(node: ast.AST) -> None:
        if isinstance(node, ast.Expression):
            check(node.body)
        elif isinstance(node, ast.BinOp) and isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
        ):
            check(node.left)
            check(node.right)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            check(node.operand)
        elif isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "ref"
            and len(node.args) == 1
            and not node.keywords
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            references.add(node.args[0].value)
        else:
            raise FormulaError("Можно использовать только числа, +, −, ×, ÷, скобки и [строки]")

    check(tree)
    return tree, frozenset(references)


@lru_cache(maxsize=2048)
def direct_ratio_references(formula: str) -> tuple[str, str] | None:
    body = compile_formula(formula)[0].body
    if not isinstance(body, ast.BinOp) or not isinstance(body.op, ast.Div):
        return None
    left, right = body.left, body.right
    if isinstance(left, ast.Call) and isinstance(right, ast.Call):
        numerator, denominator = left.args[0], right.args[0]
        if (
            isinstance(numerator, ast.Constant)
            and isinstance(numerator.value, str)
            and isinstance(denominator, ast.Constant)
            and isinstance(denominator.value, str)
        ):
            return numerator.value, denominator.value
    return None


def calculate_formula(tree: ast.Expression, resolve: Callable[[str], Decimal]) -> Decimal:
    def calculate(node: ast.AST) -> Decimal:
        if isinstance(node, ast.Expression):
            return calculate(node.body)
        if isinstance(node, ast.Constant):
            return Decimal(str(node.value))
        if isinstance(node, ast.Call):
            argument = node.args[0]
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                return resolve(argument.value)
            raise FormulaError("Недопустимая ссылка на строку")
        if isinstance(node, ast.UnaryOp):
            value = calculate(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.BinOp):
            left, right = calculate(node.left), calculate(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                if right == 0:
                    raise FormulaError("Деление на ноль")
                return left / right
        raise FormulaError("Недопустимая формула")

    return calculate(tree)


def _formula_step(
    node: ast.AST,
) -> Callable[[Callable[[str], Decimal]], Decimal]:
    """Собрать формулу в цепочку замыканий — без разбора AST на каждом дне."""
    if isinstance(node, ast.Expression):
        return _formula_step(node.body)
    if isinstance(node, ast.Constant):
        constant = Decimal(str(node.value))
        return lambda _resolve: constant
    if isinstance(node, ast.Call):
        argument = node.args[0]
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
            name = argument.value
            return lambda resolve: resolve(name)
        raise FormulaError("Недопустимая ссылка на строку")
    if isinstance(node, ast.UnaryOp):
        operand = _formula_step(node.operand)
        if isinstance(node.op, ast.USub):
            return lambda resolve: -operand(resolve)
        return operand
    if isinstance(node, ast.BinOp):
        left = _formula_step(node.left)
        right = _formula_step(node.right)
        if isinstance(node.op, ast.Add):
            return lambda resolve: left(resolve) + right(resolve)
        if isinstance(node.op, ast.Sub):
            return lambda resolve: left(resolve) - right(resolve)
        if isinstance(node.op, ast.Mult):
            return lambda resolve: left(resolve) * right(resolve)
        if isinstance(node.op, ast.Div):
            divisor_uses_rows = any(isinstance(part, ast.Call) for part in ast.walk(node.right))

            def divide(resolve: Callable[[str], Decimal]) -> Decimal:
                # Делимое считается первым, как в `calculate_formula`: при двух
                # ошибках в операндах текст остаётся прежним.
                dividend = left(resolve)
                divisor = right(resolve)
                if divisor == 0:
                    raise DivisionByZero(empty_inputs=dividend == 0 and divisor_uses_rows)
                return dividend / divisor

            return divide
    raise FormulaError("Недопустимая формула")


@lru_cache(maxsize=2048)
def formula_calculator(formula: str) -> Callable[[Callable[[str], Decimal]], Decimal]:
    """Формула, готовая к вычислению на каждый день, — одна на все общежития.

    `calculate_formula` разбирает AST на каждом вызове: на дашборде это 365 дней
    на строку. Здесь AST разбирается один раз, а вычисление — цепочка замыканий
    без `isinstance` на каждом узле. Разбор и отказы те же, что у
    `compile_formula`: формула проверяется до сборки (#291).
    """
    return _formula_step(compile_formula(formula)[0])


def format_number(value: Decimal) -> str:
    if not value.is_finite() or abs(value) > Decimal("1000000000000000"):
        raise FormulaError("Результат вне допустимого диапазона")
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def validate_row_formulas(formulas: dict[str, str | None]) -> None:
    references = {
        name: compile_formula(formula)[1] if formula else set()
        for name, formula in formulas.items()
    }
    for targets in references.values():
        if missing := targets - formulas.keys():
            raise FormulaError(f"Строка не найдена: {sorted(missing)[0]}")
    visited: set[str] = set()
    active: set[str] = set()

    def visit(name: str) -> None:
        if name in active:
            raise FormulaError("Формулы не могут ссылаться друг на друга по кругу")
        if name in visited:
            return
        active.add(name)
        for target in references[name]:
            visit(target)
        active.remove(name)
        visited.add(name)

    for name in formulas:
        visit(name)
