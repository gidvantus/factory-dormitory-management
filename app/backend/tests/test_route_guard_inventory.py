"""Инвентарный тест маршрутов: каждый маршрут с общежитием проходит гейт доступа.

Смысл теста — не проверить одну ручку, а сделать **невозможной** забытую проверку:
данные кабинета принадлежат организации, и каждый маршрут, который принимает
`dormitory_id`, обязан объявлять зависимость `OwnDormitory` — либо проверять
принадлежность внутри обработчика, если `dormitory_id` приходит телом запроса.
Новый маршрут без гейта валит этот тест, а не попадает в прод.

Тест идёт по приложению целиком, а не по списку модулей: список пришлось бы
обновлять руками, и он бы отстал от кода ровно там, где нужен.
"""

from collections.abc import Iterator
from typing import Any

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.access import require_own_dormitory
from app.action_permissions import required_action
from app.api.platform_announcements import require_platform_operator
from app.main import app
from app.security import get_current_user, require_operator_service

# Ручки, у которых `dormitory_id` приходит **телом** запроса: зависимость на путь
# их не закрывает, принадлежность проверяется внутри обработчика вызовом
# `own_dormitory(db, payload.dormitory_id, membership)`. Запись здесь — обещание,
# что проверка есть; мёртвых записей не бывает, это отдельный тест.
BODY_GUARDED: dict[tuple[str, str], str] = {
    ("post", "/api/personnel/records"): "own_dormitory(db, payload.dormitory_id, membership)",
    ("post", "/api/personnel/link"): "own_dormitory(db, payload.dormitory_id, membership)",
    ("put", "/api/personnel/card-columns"): (
        "весь набор общежитий проверяется по scoped_dormitories до блокировок и записи"
    ),
    ("post", "/api/personnel/arrivals"): (
        "writable_dormitory → own_dormitory(db, payload.dormitory_id, membership)"
    ),
    ("put", "/api/personnel/arrivals/{plan_id}"): (
        "writable_dormitory → own_dormitory и для общежития плана, и для нового"
    ),
    ("post", "/api/personnel/arrivals/{plan_id}/people/{person_id}/reschedule"): (
        "person_plan → writable_dormitory → own_dormitory для обоих общежитий"
    ),
    ("post", "/api/personnel/arrivals/from-employee/{employee_id}"): (
        "writable_dormitory → own_dormitory(db, payload.dormitory_id, membership)"
    ),
    ("put", "/api/personnel/employees/{employee_id}/next-shift"): (
        "own_dormitory(db, payload.dormitory_id, membership)"
    ),
    ("post", "/api/personnel/rows"): "own_dormitory(db, payload.dormitory_id, membership)",
    ("post", "/api/report-templates"): "own_dormitory(db, payload.dormitory_id, membership)",
    ("post", "/api/dormitory-templates"): "own_dormitory(db, payload.dormitory_id, membership)",
    ("post", "/api/dashboard/summary/preview"): (
        "источники сводки проверяются по scoped_dormitories организации "
        "через validate_summary_report_sources"
    ),
    ("put", "/api/dashboard/layout"): (
        "summary_settings проверяются по scoped_dormitories организации "
        "через validate_summary_report_sources"
    ),
    ("post", "/api/dashboard/preview"): "validate_config(..., organization_id) в источнике",
    ("post", "/api/dashboard/blocks"): "validate_config(..., organization_id) в источнике",
    (
        "put",
        "/api/dashboard/blocks/{block_id}",
    ): "validate_config(..., organization_id) в источнике",
    ("post", "/api/statistics/preview"): (
        "расчёт идёт по отфильтрованному списку общежитий организации"
    ),
    ("post", "/api/statistics/reports"): "validate_blocks → validate_config с organization_id",
    (
        "put",
        "/api/statistics/reports/{report_id}",
    ): "validate_blocks → validate_config с organization_id",
}

# Маршруты, которые обход `api_routes` обязан видеть, но которых намеренно нет
# в публичной схеме (`include_in_schema=False`). `/metrics` — служебный вход
# Prometheus вне `/api` и вне клиентского контракта (#213).
UNDOCUMENTED_PATHS: set[str] = {"/metrics"}


def api_routes() -> Iterator[tuple[str, APIRoute]]:
    """Все маршруты приложения с полным путём.

    Обход рекурсивный, потому что форма хранения зависит от версии FastAPI:

    * начиная с 0.14x `include_router` кладёт в `app.routes` **обёртку**
      включённого роутера (`_IncludedRouter` с `original_router` и
      `include_context`), а сами `APIRoute` лежат внутри неё. Проверено на
      FastAPI 0.159 (образ стенда): `app.routes` — 33 обёртки и ни одного
      `APIRoute`, поэтому обход без рекурсии не нашёл бы ни одной доменной ручки;
    * в более старых версиях `include_router` копирует маршруты в приложение
      сразу с уже склеенным путём, и тогда срабатывает ветка `isinstance`.

    Что обход не протух, сторожит `test_walked_paths_match_the_documented_ones`:
    множество путей обязано совпасть с `openapi.json`. Тихая деградация обхода
    (ноль маршрутов, удвоенный префикс) валит тест, а не проходит незамеченной.
    """

    yield from _walk(app, "")


def _walk(node: Any, prefix: str) -> Iterator[tuple[str, APIRoute]]:
    for route in getattr(node, "routes", []):
        inner = getattr(route, "original_router", None)
        if inner is not None:
            # Префикс включения уже содержит префикс самого роутера.
            captured = getattr(route, "include_context", None)
            own_prefix = getattr(captured, "prefix", None) or prefix + inner.prefix
            yield from _walk(inner, own_prefix)
        elif isinstance(route, APIRoute):
            # Схема называется по `path_format`: у маршрута с конвертером
            # (`/uploads/{key:path}`) `route.path` хранит конвертер, а в
            # `openapi.json` путь записан как `/uploads/{key}`. Без этого
            # сверка путей падала бы на каждом таком маршруте.
            yield prefix + (route.path_format or route.path), route


def _gated(dependant: Any) -> bool:
    """Есть ли в дереве зависимостей этого маршрута `require_own_dormitory`."""
    if getattr(dependant, "call", None) is require_own_dormitory:
        return True
    return any(_gated(child) for child in getattr(dependant, "dependencies", []))


def _schema_has_dormitory_id(schemas: dict[str, Any], name: str, seen: frozenset[str]) -> bool:
    """Есть ли в схеме (на любой глубине) поле `dormitory_id`."""
    if name in seen or name not in schemas:
        return False
    schema = schemas[name]
    properties: dict[str, Any] = schema.get("properties") or {}
    if "dormitory_id" in properties:
        return True
    nested = frozenset({*seen, name})
    return any(_value_has_dormitory_id(schemas, value, nested) for value in properties.values())


def _value_has_dormitory_id(schemas: dict[str, Any], value: Any, seen: frozenset[str]) -> bool:
    if isinstance(value, list):
        return any(_value_has_dormitory_id(schemas, item, seen) for item in value)
    if not isinstance(value, dict):
        return False
    reference = value.get("$ref")
    if (
        isinstance(reference, str)
        and reference.startswith("#/components/schemas/")
        and _schema_has_dormitory_id(schemas, reference.rsplit("/", 1)[-1], seen)
    ):
        return True
    return any(
        _value_has_dormitory_id(schemas, item, seen)
        for key, item in value.items()
        if key not in ("$ref",)
    )


def body_has_dormitory_id(operation: dict[str, Any], schemas: dict[str, Any]) -> bool:
    """Есть ли `dormitory_id` в схеме тела запроса этой операции."""
    body = operation.get("requestBody") or {}
    for media in (body.get("content") or {}).values():
        if _value_has_dormitory_id(schemas, media.get("schema") or {}, frozenset()):
            return True
    return False


def guarded_body_operations() -> set[tuple[str, str]]:
    schema = app.openapi()
    schemas = schema.get("components", {}).get("schemas", {})
    operations: set[tuple[str, str]] = set()
    for path, item in schema["paths"].items():
        for method, operation in item.items():
            if method not in ("get", "post", "put", "patch", "delete"):
                continue
            if body_has_dormitory_id(operation, schemas):
                operations.add((method, path))
    return operations


def test_walked_paths_match_the_documented_ones() -> None:
    """Обход маршрутов не протух: пути совпадают с `openapi.json` целиком.

    Проверка нужна потому, что форма хранения маршрутов в `app.routes` зависит от
    версии FastAPI: если обход перестанет видеть вложенные роутеры, остальные
    проверки этого файла станут пустыми и «зелёными». Расхождение с публичной
    схемой — единственный признак, который это ловит.

    `UNDOCUMENTED_PATHS` — маршруты, которые обход обязан видеть, но которых нет
    в схеме намеренно (`include_in_schema=False`): `/metrics` для Prometheus
    живёт вне клиентского контракта (#213).
    """
    walked = {path for path, _ in api_routes()}

    assert walked == set(app.openapi()["paths"]) | UNDOCUMENTED_PATHS


def test_every_dormitory_path_route_declares_the_gate() -> None:
    """Маршрут с `{dormitory_id}` в пути обязан объявлять `OwnDormitory`."""
    missing = [
        f"{sorted(route.methods or set())} {path}"
        for path, route in api_routes()
        if "{dormitory_id}" in path and not _gated(route.dependant)
    ]

    assert not missing, "маршруты без OwnDormitory: " + ", ".join(sorted(missing))


def test_every_body_with_dormitory_id_is_guarded() -> None:
    """Маршрут с `dormitory_id` в теле — под зависимостью или в белом списке."""
    by_path: dict[tuple[str, str], APIRoute] = {}
    for path, route in api_routes():
        for method in route.methods or set():
            by_path[(method.lower(), path)] = route

    unguarded = []
    for method, path in sorted(guarded_body_operations()):
        if (method, path) in BODY_GUARDED:
            continue
        guarded_route: APIRoute | None = by_path.get((method, path))
        if guarded_route is not None and _gated(guarded_route.dependant):
            continue
        unguarded.append(f"{method.upper()} {path}")

    assert not unguarded, "тело с dormitory_id без гейта: " + ", ".join(unguarded)


def test_body_guarded_list_has_no_dead_entries() -> None:
    """Белый список не копится: каждая запись — по-прежнему ручка с телом."""
    guarded = guarded_body_operations()
    dead = sorted(
        f"{method.upper()} {path}" for method, path in BODY_GUARDED if (method, path) not in guarded
    )

    assert not dead, "мёртвые записи белого списка: " + ", ".join(dead)


def test_own_dormitory_is_a_dependency_of_every_guarded_route() -> None:
    """Обратная проверка: гейт объявлен не где-то, а в зависимостях маршрута."""
    gated = [
        path for path, route in api_routes() if "{dormitory_id}" in path and _gated(route.dependant)
    ]

    assert gated, "ни один маршрут не объявляет OwnDormitory: проверка ничего не сторожит"


# --- Действия внутри общежития (#346) -----------------------------------------
#
# Флаг раздела «Общежития» открывает карточку, но не всякое действие в ней.
# Инвентарь ниже перечисляет каждый изменяющий маршрут этих роутеров: либо он
# закрыт действием, либо разрешён явно. Новый маршрут без строки в одном из двух
# списков валит тест, а не попадает в прод незамеченным.

ACTION_FORBIDDEN: dict[tuple[str, str], str] = {
    ("POST", "/api/dormitories"): "dormitory_manage",
    ("PATCH", "/api/dormitories/{dormitory_id}"): "dormitory_manage",
    ("PUT", "/api/dormitories/{dormitory_id}/curator"): "dormitory_manage",
    ("POST", "/api/dormitories/{dormitory_id}/hostels"): "hostel_manage",
    ("POST", "/api/dormitories/{dormitory_id}/hostels/templates"): "hostel_manage",
    ("PUT", "/api/dormitories/{dormitory_id}/hostels/{hostel_id}/settings"): "hostel_manage",
    ("PATCH", "/api/dormitories/{dormitory_id}/hostels/{hostel_id}/name"): "hostel_manage",
    ("POST", "/api/dormitories/{dormitory_id}/hostels/{hostel_id}/restore"): "hostel_manage",
    ("DELETE", "/api/dormitories/{dormitory_id}/hostels/{hostel_id}"): "hostel_manage",
    ("PUT", "/api/dormitories/{dormitory_id}/settings"): "table_settings",
    ("PUT", "/api/dormitories/{dormitory_id}/settings/transfer-columns"): "table_settings",
    ("PUT", "/api/dormitories/{dormitory_id}/tabs/{tab_id}/arrival-inflow"): "table_settings",
    ("POST", "/api/dormitories/{dormitory_id}/tables/{table_key}/columns"): "table_settings",
    ("PATCH", "/api/dormitories/{dormitory_id}/tables/{table_key}/columns/{column_id}"): (
        "table_settings"
    ),
    ("DELETE", "/api/dormitories/{dormitory_id}/tables/{table_key}/columns/{column_id}"): (
        "table_settings"
    ),
    (
        "POST",
        "/api/dormitories/{dormitory_id}/tables/{table_key}/columns/{column_id}/restore",
    ): "table_settings",
    ("POST", "/api/dormitories/{dormitory_id}/tabs"): "table_settings",
    ("PATCH", "/api/dormitories/{dormitory_id}/tabs/{tab_id}"): "table_settings",
    ("DELETE", "/api/dormitories/{dormitory_id}/tabs/{tab_id}"): "table_settings",
    ("POST", "/api/dormitories/{dormitory_id}/tabs/{tab_id}/table"): "table_settings",
    ("PATCH", "/api/dormitories/{dormitory_id}/sections/{key}"): "table_settings",
    ("DELETE", "/api/dormitories/{dormitory_id}/sections/{key}"): "table_settings",
    ("POST", "/api/dormitory-templates"): "table_settings",
    ("DELETE", "/api/dormitory-templates/{template_id}"): "table_settings",
    ("POST", "/api/report-templates"): "table_settings",
    ("DELETE", "/api/report-templates/{template_id}"): "table_settings",
    ("PUT", "/api/personnel/bindings/{dormitory_id}/{table_key}"): "table_settings",
}

# Изменяющие маршруты тех же роутеров, которые коменданту разрешены: строки
# проживающих/притока/оттока/выплат/отчёта, заполнение ячеек, импорт хостелов и
# архив. Список явный, чтобы новый маршрут не стал разрешённым по умолчанию.
ACTION_ALLOWED: set[tuple[str, str]] = {
    ("POST", "/api/dormitories/{dormitory_id}/hostels/import"),
    ("POST", "/api/dormitories/{dormitory_id}/hostels/import/{import_id}/confirm"),
    ("PUT", "/api/dormitories/{dormitory_id}/hostels/{hostel_id}/cells/{report_date}/{field}"),
    ("POST", "/api/dormitories/{dormitory_id}/tabs/{tab_id}/rows"),
    ("POST", "/api/dormitories/{dormitory_id}/tabs/{tab_id}/arrival-status"),
    ("POST", "/api/dormitories/{dormitory_id}/tabs/{tab_id}/clear"),
    ("DELETE", "/api/dormitories/{dormitory_id}/tabs/{tab_id}/rows/{row_id}"),
    ("PUT", "/api/dormitories/{dormitory_id}/tabs/{tab_id}/rows/{row_id}/days/{day}"),
    ("POST", "/api/dormitories/{dormitory_id}/sections/{key}/clear"),
    ("POST", "/api/dormitories/{dormitory_id}/tables/archive/rows"),
    ("DELETE", "/api/dormitories/{dormitory_id}/tables/archive/rows/{row_id}"),
    ("PUT", "/api/dormitories/{dormitory_id}/tables/{table_key}/rows/{row_id}/cells/{column_id}"),
    ("POST", "/api/dormitories/{dormitory_id}/tables/{table_key}/rows/{row_id}/deletion"),
    ("POST", "/api/dormitories/{dormitory_id}/data-transfer/{table_key}/import"),
    ("POST", "/api/dormitories/{dormitory_id}/data-transfer/{table_key}/import/jobs"),
    (
        "POST",
        "/api/dormitories/{dormitory_id}/data-transfer/{table_key}/import/jobs/{job_id}/cancel",
    ),
    (
        "PUT",
        "/api/dormitories/{dormitory_id}/cell-fill/{table_key}/rows/{row_id}/selection/{column_id}",
    ),
    ("PUT", "/api/dormitories/{dormitory_id}/report/cells"),
    ("POST", "/api/dormitories/{dormitory_id}/report/rows"),
    ("DELETE", "/api/dormitories/{dormitory_id}/report/rows/{row_id}"),
    ("PATCH", "/api/dormitories/{dormitory_id}/report/rows/{row_id}"),
    ("PUT", "/api/dormitories/{dormitory_id}/report/rows/{row_id}/cells/{report_date}"),
    ("PATCH", "/api/dormitories/{dormitory_id}/report/rows/{row_id}/move"),
    # Остальное под префиксом общежития к таблицам и карточке не относится:
    # правила уведомлений, отметка готовности отчёта и личный вид таблицы.
    ("POST", "/api/dormitories/{dormitory_id}/telegram-rules"),
    ("PUT", "/api/dormitories/{dormitory_id}/telegram-rules/{rule_id}"),
    ("DELETE", "/api/dormitories/{dormitory_id}/telegram-rules/{rule_id}"),
    ("POST", "/api/dormitories/{dormitory_id}/telegram-rules/preview"),
    ("PUT", "/api/dormitories/{dormitory_id}/report-readiness"),
    ("PUT", "/api/dormitories/{dormitory_id}/table-views/{key}"),
    ("PUT", "/api/dormitories/{dormitory_id}/table-views/{key}/zoom"),
    ("POST", "/api/dormitories/{dormitory_id}/residents"),
    ("DELETE", "/api/dormitories/{dormitory_id}/residents/{resident_id}"),
    ("PATCH", "/api/dormitories/{dormitory_id}/residents/{resident_id}"),
    ("POST", "/api/dormitories/{dormitory_id}/residents/{resident_id}/outflow"),
    ("POST", "/api/dormitories/{dormitory_id}/residents/{resident_id}/outflow/preview"),
    ("POST", "/api/dormitories/{dormitory_id}/residents/{resident_id}/payments/{kind}"),
    ("POST", "/api/dormitories/{dormitory_id}/residents/{resident_id}/transfer"),
    ("POST", "/api/dormitories/{dormitory_id}/residents/{resident_id}/transfer/preview"),
    ("POST", "/api/dormitories/{dormitory_id}/inflow"),
    ("POST", "/api/dormitories/{dormitory_id}/inflow/entries"),
    ("DELETE", "/api/dormitories/{dormitory_id}/inflow/{row_id}"),
    ("PATCH", "/api/dormitories/{dormitory_id}/inflow/{row_id}"),
    ("PATCH", "/api/dormitories/{dormitory_id}/inflow/{row_id}/transfer-departure"),
    ("POST", "/api/dormitories/{dormitory_id}/inflow/{row_id}/settlement/cancel"),
    ("POST", "/api/dormitories/{dormitory_id}/inflow/{row_id}/settlement/cancel/preview"),
    ("POST", "/api/dormitories/{dormitory_id}/inflow/{row_id}/{action}"),
    ("POST", "/api/dormitories/{dormitory_id}/inflow/{row_id}/{action}/preview"),
    ("POST", "/api/dormitories/{dormitory_id}/outflow"),
    ("DELETE", "/api/dormitories/{dormitory_id}/outflow/{row_id}"),
    ("PATCH", "/api/dormitories/{dormitory_id}/outflow/{row_id}"),
    ("POST", "/api/dormitories/{dormitory_id}/outflow/{row_id}/evict"),
    ("POST", "/api/dormitories/{dormitory_id}/outflow/{row_id}/evict/preview"),
    ("POST", "/api/dormitories/{dormitory_id}/payments/{kind}"),
    ("DELETE", "/api/dormitories/{dormitory_id}/payments/{kind}"),
    ("DELETE", "/api/dormitories/{dormitory_id}/payments/{kind}/{row_id}"),
    ("PATCH", "/api/dormitories/{dormitory_id}/payments/{kind}/{row_id}"),
}

ACTION_PREFIXES = (
    "/api/dormitories",
    "/api/dormitory-templates",
    "/api/report-templates",
    "/api/custom-tab-templates",
    "/api/personnel/bindings",
)


def _mutating_routes_in_scope() -> set[tuple[str, str]]:
    operations: set[tuple[str, str]] = set()
    for path, route in api_routes():
        if not path.startswith(ACTION_PREFIXES):
            continue
        for method in route.methods or set():
            if method.upper() in ("GET", "HEAD", "OPTIONS"):
                continue
            operations.add((method.upper(), path))
    return operations


def test_action_inventory_maps_every_mutating_route() -> None:
    """Каждый изменяющий маршрут закрыт действием или разрешён явно."""
    classified = {**ACTION_FORBIDDEN}
    declared = set(classified) | ACTION_ALLOWED
    actual = _mutating_routes_in_scope()

    assert not (declared - actual), f"мёртвые записи инвентаря: {sorted(declared - actual)}"
    assert not (actual - declared), f"неразобранные маршруты: {sorted(actual - declared)}"


def test_action_rules_match_the_inventory() -> None:
    """`required_action` отдаёт объявленное действие, а разрешённые — `None`."""
    mismatches = [
        f"{method} {path}: {required_action(path, method)!r} != {action!r}"
        for (method, path), action in ACTION_FORBIDDEN.items()
        if required_action(path, method) != action
    ]
    allowed_but_blocked = [
        f"{method} {path}: {required_action(path, method)!r}"
        for method, path in ACTION_ALLOWED
        if required_action(path, method) is not None
    ]

    assert not mismatches, "; ".join(mismatches)
    assert not allowed_but_blocked, "; ".join(allowed_but_blocked)


# --- Платформенные объявления (#414) --------------------------------------
#
# Маршруты объявлений не содержат `{dormitory_id}`, поэтому в инвентарь
# OwnDormitory не входят. Но у них свой гейт: пользовательские ручки закрыты
# сессией (`get_current_user`), публикация и снятие — `require_platform_operator`
# (сервисный токен оператора или роль owner/admin в сессии), реестр оператора —
# только сервисным токеном. Проверка дерева зависимостей не даёт новой ручке
# остаться без гейта: забытый `Depends(...)` валит тест, а не прод.

PLATFORM_ANNOUNCEMENTS_PATH = "/api/platform/announcements"


def _depends_on(dependant: Any, target: Any) -> bool:
    """Есть ли в дереве зависимостей маршрута конкретная функция-гейт."""
    if getattr(dependant, "call", None) is target:
        return True
    return any(_depends_on(child, target) for child in getattr(dependant, "dependencies", []))


def _routes_by_operation() -> dict[tuple[str, str], APIRoute]:
    by_operation: dict[tuple[str, str], APIRoute] = {}
    for path, route in api_routes():
        for method in route.methods or set():
            by_operation[(method.lower(), path)] = route
    return by_operation


def test_platform_announcements_every_route_declares_its_gate() -> None:
    """У каждой ручки объявлений объявлен гейт: сессия, роль или токен оператора."""
    routes = _routes_by_operation()
    expected = {
        ("get", PLATFORM_ANNOUNCEMENTS_PATH): get_current_user,
        ("post", f"{PLATFORM_ANNOUNCEMENTS_PATH}/{{announcement_id}}/read"): get_current_user,
        ("post", PLATFORM_ANNOUNCEMENTS_PATH): require_platform_operator,
        (
            "patch",
            f"{PLATFORM_ANNOUNCEMENTS_PATH}/{{announcement_id}}",
        ): require_platform_operator,
        ("get", f"{PLATFORM_ANNOUNCEMENTS_PATH}/all"): require_operator_service,
    }
    for operation, gate in expected.items():
        route = routes.get(operation)
        assert route is not None, f"маршрут не найден: {operation}"
        assert _depends_on(route.dependant, gate), (
            f"{operation[0].upper()} {operation[1]} не объявляет гейт {gate.__name__}"
        )


def test_platform_announcements_routes_refuse_anonymous_requests() -> None:
    """Без сессии и без токена все ручки объявлений отвечают `401`."""
    client = TestClient(app)
    for method, path in [
        ("get", PLATFORM_ANNOUNCEMENTS_PATH),
        ("get", f"{PLATFORM_ANNOUNCEMENTS_PATH}/all"),
        ("post", PLATFORM_ANNOUNCEMENTS_PATH),
        ("patch", f"{PLATFORM_ANNOUNCEMENTS_PATH}/1"),
        ("post", f"{PLATFORM_ANNOUNCEMENTS_PATH}/1/read"),
    ]:
        response = client.request(method, path, json={"title": "Текст", "text": "Текст"})
        assert response.status_code == 401, f"{method.upper()} {path}: {response.status_code}"
