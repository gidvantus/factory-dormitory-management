"""Дубли карточек сотрудников для кабинета оператора (#423).

Контур платформенный: ручки открывает сервисный токен `X-Operator-Token`, а
данные те же, что у «Персонала». Состав группы и право на слияние проверяет
сервер: карточки группируются только внутри одной организации и только среди
корней (`merged_into_id IS NULL`). Скрытая слиянием карточка дублем не считается.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class DuplicateSources(BaseModel):
    """Сколько строк-источников прямо или через группу слияния ведёт на карточку."""

    residents: int
    inflow: int
    outflow: int
    archive: int
    custom: int
    payments: int


class DuplicateCard(BaseModel):
    """Карточка сотрудника в группе дублей."""

    id: str
    full_name: str | None
    personnel_number: str | None
    alias_numbers: list[str]
    phone: str | None
    identity_status: Literal["pending", "confirmed"]
    is_archived: bool
    sources: DuplicateSources
    created_at: datetime


class DuplicateGroup(BaseModel):
    """Группа карточек с общим нормализованным номером или ФИО."""

    key: str
    value: str
    organization_id: int
    cards: list[DuplicateCard]


class DuplicatesResponse(BaseModel):
    """Две выборки дублей: по табельному номеру и по ФИО."""

    by_number: list[DuplicateGroup]
    by_name: list[DuplicateGroup]


class DuplicatesMergeRequest(BaseModel):
    """Тело слияния дублей из операторки.

    Поля объявлены необязательными на уровне схемы, а их обязательность и
    проверка состава проверяются в обработчике: контракт обещает `422` с
    понятным русским `detail`, а не список ошибок валидации. Лишние поля
    запрещены.
    """

    model_config = ConfigDict(extra="forbid")

    keep_id: str | None = None
    remove_ids: list[str] | None = None


class DuplicatesMoved(BaseModel):
    """Сколько ссылок перенесено на оставляемую карточку по таблицам."""

    residents: int
    inflow: int
    outflow: int
    archive: int
    custom: int
    payments: int
    events: int
    aliases: int
    notes: int
    plans: int
    arrivals: int


class DuplicatesMergeResponse(BaseModel):
    """Итог слияния: оставленная карточка, удалённые и счётчики переноса."""

    ok: Literal[True] = True
    kept_id: str
    removed_ids: list[str]
    moved: DuplicatesMoved
