"""Состояние стандартных разделов и подвкладок одного общежития."""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.dormitory import Dormitory

SECTIONS = {
    "report": "Общий отчёт",
    "places": "Размещение персонала",
    "residents": "Проживающие",
    "movement": "Движение персонала",
    "inflow": "Приток",
    "outflow": "Отток",
    "payments": "Выплаты",
    "advance": "На аванс",
    "settlement": "На расчёт",
    "archive": "Архив",
}
PARENTS = {
    "inflow": "movement",
    "outflow": "movement",
    "advance": "payments",
    "settlement": "payments",
}
STANDARD_CLEAR_LIST_DEFAULTS = {
    "residents": False,
    "inflow": False,
    "outflow": False,
    "advance": True,
    "settlement": True,
}
STANDARD_ADD_ROW_SECTIONS = frozenset(
    {"report", "residents", "inflow", "outflow", "advance", "settlement", "archive"}
)
STANDARD_DELETE_EMPTY_ROW_SECTIONS = frozenset(
    {"residents", "inflow", "outflow", "advance", "settlement", "archive"}
)


def locked_dormitory(db: Session, dormitory_id: int) -> Dormitory:
    item = db.scalar(
        select(Dormitory)
        .where(Dormitory.id == dormitory_id)
        # Сериализуем правки, оставляя возможность добавить задание с FK на общежитие.
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if item is None:
        raise HTTPException(404, "Общежитие не найдено")
    return item


def section_status(dormitory: Dormitory, key: str) -> str:
    return (dormitory.section_states or {}).get(key, "active")


def section_parents(dormitory: Dormitory) -> dict[str, str | None]:
    return {**PARENTS, **(dormitory.section_parents or {})}


def section_ancestors(dormitory: Dormitory, key: str) -> list[str]:
    result = [key]
    parents = section_parents(dormitory)
    while (parent := parents.get(result[-1])) and parent not in result:
        result.append(parent)
    return result


def require_section(
    db: Session, dormitory_id: int, key: str, *, writable: bool = False
) -> Dormitory:
    dormitory = locked_dormitory(db, dormitory_id) if writable else db.get(Dormitory, dormitory_id)
    if dormitory is None:
        raise HTTPException(404, "Общежитие не найдено")
    for current in reversed(section_ancestors(dormitory, key)):
        if not current:
            continue
        state = section_status(dormitory, current)
        if state == "deleted":
            raise HTTPException(
                409,
                f"Раздел «{SECTIONS[current]}» удалён. Добавьте его через «Управление вкладками».",
            )
        if writable and state == "hidden":
            raise HTTPException(
                409,
                f"Вкладка «{SECTIONS[current]}» скрыта и доступна только для просмотра. "
                "Сначала восстановите её.",
            )
    return dormitory


def require_section_writable(db: Session, dormitory_id: int, key: str) -> None:
    require_section(db, dormitory_id, key, writable=True)


def require_clear_list(db: Session, dormitory_id: int, key: str) -> None:
    dormitory = require_section(db, dormitory_id, key, writable=True)
    if not (dormitory.standard_clear_list or {}).get(key, STANDARD_CLEAR_LIST_DEFAULTS[key]):
        raise HTTPException(409, "Очистка списка отключена в настройках вкладки")


def require_standard_add_row(db: Session, dormitory_id: int, key: str) -> None:
    dormitory = require_section(db, dormitory_id, key, writable=True)
    if not (dormitory.standard_add_row or {}).get(key, True):
        raise HTTPException(409, "Добавление строк отключено в настройках вкладки")
