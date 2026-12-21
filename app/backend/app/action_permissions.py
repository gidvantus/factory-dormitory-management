"""Действия внутри общежития, закрытые отдельными флагами должности.

Раздел «Общежития» — это ещё не право управлять самим общежитием. Комендант
открывает карточку, правит строки и заполняет ячейки, но не создаёт и не
архивирует общежития, не заводит хостелы и не меняет настройки таблиц. Проверка
стоит на сервере: прямой запрос в обход интерфейса получает `403`.

Правила — это точные шаблоны пути и метода. Разрешённые подпути (`строки`,
`импорт`, `заполнение ячеек`, `архив`) ни в одно правило не попадают, поэтому
проверять их отдельно не нужно. `tests/test_action_permissions.py` держит
инвентарь: каждый маршрут приложения обязан быть отнесён к действию или явно
оставлен разрешённым.
"""

import re
from dataclasses import dataclass

DORMITORY_FORBIDDEN_DETAIL = "Нет права на управление общежитием"
HOSTEL_FORBIDDEN_DETAIL = "Нет права на управление хостелами"
TABLE_SETTINGS_FORBIDDEN_DETAIL = "Нет права на изменение настроек таблиц"

ACTION_DETAILS = {
    "dormitory_manage": DORMITORY_FORBIDDEN_DETAIL,
    "hostel_manage": HOSTEL_FORBIDDEN_DETAIL,
    "table_settings": TABLE_SETTINGS_FORBIDDEN_DETAIL,
}

# Один сегмент пути: идентификатор общежития, хостела, таблицы, вкладки или дата.
_ID = r"[^/]+"


@dataclass(frozen=True)
class ActionRule:
    pattern: re.Pattern[str]
    methods: frozenset[str]
    action: str

    def matches(self, path: str, method: str) -> bool:
        return method in self.methods and self.pattern.fullmatch(path) is not None


def _rule(pattern: str, methods: tuple[str, ...], action: str) -> ActionRule:
    return ActionRule(re.compile(pattern), frozenset(methods), action)


RULES: tuple[ActionRule, ...] = (
    # Управление самой карточкой общежития: создание, правка, архив, куратор.
    _rule(r"/api/dormitories", ("POST",), "dormitory_manage"),
    _rule(rf"/api/dormitories/{_ID}", ("PATCH",), "dormitory_manage"),
    _rule(rf"/api/dormitories/{_ID}/curator", ("PUT",), "dormitory_manage"),
    # Хостелы: добавление, правка названия, настройки, восстановление, удаление.
    _rule(rf"/api/dormitories/{_ID}/hostels", ("POST",), "hostel_manage"),
    _rule(rf"/api/dormitories/{_ID}/hostels/templates", ("POST",), "hostel_manage"),
    _rule(rf"/api/dormitories/{_ID}/hostels/{_ID}/settings", ("PUT",), "hostel_manage"),
    _rule(rf"/api/dormitories/{_ID}/hostels/{_ID}/name", ("PATCH",), "hostel_manage"),
    _rule(rf"/api/dormitories/{_ID}/hostels/{_ID}/restore", ("POST",), "hostel_manage"),
    _rule(rf"/api/dormitories/{_ID}/hostels/{_ID}", ("DELETE",), "hostel_manage"),
    # Настройки таблиц: параметры общежития, столбцы, вкладки, секции, шаблоны.
    _rule(rf"/api/dormitories/{_ID}/settings", ("PUT",), "table_settings"),
    _rule(rf"/api/dormitories/{_ID}/tabs/{_ID}/arrival-inflow", ("PUT",), "table_settings"),
    _rule(
        rf"/api/dormitories/{_ID}/settings/transfer-columns",
        ("PUT",),
        "table_settings",
    ),
    _rule(rf"/api/dormitories/{_ID}/tables/{_ID}/columns", ("POST",), "table_settings"),
    _rule(
        rf"/api/dormitories/{_ID}/tables/{_ID}/columns/{_ID}",
        ("PATCH", "DELETE"),
        "table_settings",
    ),
    _rule(
        rf"/api/dormitories/{_ID}/tables/{_ID}/columns/{_ID}/restore",
        ("POST",),
        "table_settings",
    ),
    _rule(rf"/api/dormitories/{_ID}/tabs", ("POST",), "table_settings"),
    _rule(rf"/api/dormitories/{_ID}/tabs/{_ID}", ("PATCH", "DELETE"), "table_settings"),
    _rule(rf"/api/dormitories/{_ID}/tabs/{_ID}/table", ("POST",), "table_settings"),
    _rule(rf"/api/dormitories/{_ID}/sections/{_ID}", ("PATCH", "DELETE"), "table_settings"),
    _rule(r"/api/dormitory-templates", ("POST",), "table_settings"),
    _rule(rf"/api/dormitory-templates/{_ID}", ("DELETE",), "table_settings"),
    _rule(r"/api/report-templates", ("POST",), "table_settings"),
    _rule(rf"/api/report-templates/{_ID}", ("DELETE",), "table_settings"),
    _rule(rf"/api/personnel/bindings/{_ID}/{_ID}", ("PUT",), "table_settings"),
)


def required_action(path: str, method: str) -> str | None:
    """Какое действие закрывает этот маршрут, или `None`, если он разрешён."""
    if method in ("GET", "HEAD", "OPTIONS"):
        return None
    normalized = method.upper()
    for rule in RULES:
        if rule.matches(path, normalized):
            return rule.action
    return None
