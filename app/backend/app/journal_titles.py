"""Человекочитаемые подписи и тексты снимка «было → стало» журнала действий.

Снимок (`audit_events.changes`) хранит технические имена таблицы и колонки, а
значения — в том виде, в каком их записало маскирование: маска и отпечаток,
скрытый свободный текст, обрезанное значение. Подписи и тексты считаются **на
чтении** и в базу не пишутся: запись журнала от этого модуля не меняется, а
незнакомое поле честно печатается своим кодом.

Подписи полей проживающих, выплат и отчётов берутся из того же словаря, что и
читаемая история общежития (`app.dormitory_history`), — один источник правды,
без копии в этом модуле.
"""

import json
import re
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.audit import FINGERPRINT_KEY, FREE_TEXT_MARK, LENGTH_KEY, MASKED_KEY
from app.dormitory_history import LABELS, PLACE_LABELS

JOURNAL_ZONE = ZoneInfo("Europe/Moscow")

# Имя таблицы в снимке → название сущности в интерфейсе. Порядок таблиц не
# важен; словарь покрывает те сущности, что чаще всего попадают в правки.
TABLE_TITLES: dict[str, str] = {
    "organizations": "Организация",
    "organization_members": "Участник организации",
    "dormitories": "Общежитие",
    "hostels": "Хостел",
    "hostel_cells": "Ячейка размещения",
    "hostel_occupancy_changes": "Изменение размещения",
    "residents": "Проживающий",
    "personnel_inflow": "Приток",
    "personnel_outflow": "Отток",
    "payment_entries": "Выплата",
    "report_rows": "Строка отчёта",
    "report_cells": "Значение отчёта",
    "archive_entries": "Архивная запись",
    "custom_tab_entries": "Строка пользовательской вкладки",
    "table_columns": "Колонка таблицы",
}

# Имя колонки → подпись. Проживающие, выплаты и отчёты переиспользуют словарь
# истории общежития; остальные колонки перечислены здесь, потому что метаданных
# подписей у моделей нет.
FIELD_TITLES: dict[str, str] = {
    **LABELS,
    **PLACE_LABELS,
    "id": "Идентификатор",
    "name": "Название",
    "inn": "ИНН",
    "kpp": "КПП",
    "ogrn": "ОГРН",
    "address": "Адрес",
    "tariff_id": "Тариф",
    "tariff_ends_at": "Тариф действует до",
    "next_tariff_id": "Следующий тариф",
    "next_tariff_ends_at": "Следующий тариф действует до",
    "extra_seats": "Дополнительные места",
    "organization_id": "Организация",
    "user_id": "Пользователь",
    "role": "Роль",
    "role_id": "Роль организации",
    "created_by_id": "Создал",
    "curator_id": "Курирующий комендант",
    "client_name": "Заказчик",
    "section_states": "Состояние разделов",
    "section_parents": "Родительские разделы",
    "exchange_options": "Настройки обмена",
    "standard_clear_list": "Список очистки",
    "standard_add_row": "Добавление строк",
    "standard_period_filters": "Фильтры периода",
    "transfer_column_mappings": "Сопоставление колонок",
    "is_archived": "В архиве",
    "dormitory_id": "Общежитие",
    "active_from_month": "Действует с месяца",
    "active_until_month": "Действует до месяца",
    "layouts": "Планировки",
    "layout_version": "Версия планировки",
    "occupancy_since": "Размещение с",
    "resident_fields_since": "Поля проживающих с",
    "resident_history_since": "История проживающих с",
    "history_started_on": "История с",
    "hostel_id": "Хостел",
    "report_date": "Дата отчёта",
    "field": "Поле",
    "value": "Значение",
    "updated_at": "Обновлено",
    "created_at": "Создано",
    "last_seen_at": "Последняя активность",
    "deactivated_at": "Доступ отключён с",
    "resident_id": "Проживающий",
    "day": "День",
    "men": "Мужчин",
    "women": "Женщин",
    "total": "Всего",
    "fields": "Поля",
    "employee_id": "Сотрудник",
    "custom_values": "Дополнительные значения",
    "citizenship": "Гражданство",
    "resident_values": "Поля проживающего",
    "processed_as": "Результат обработки",
    "processed_row_id": "Строка обработки",
    "processed_at": "Дата обработки",
    "departure_date": "Дата выезда",
    "evicted_at": "Выселение",
    "kind": "Вид",
    "source_resident_id": "Проживающий",
    "metric_key": "Показатель",
    "position": "Порядок",
    "formula": "Формула",
    "display_percent": "Показывать проценты",
    "link": "Связь",
    "row_id": "Строка отчёта",
    "tab_id": "Вкладка",
    "calendar_values": "Календарь",
    "fill_selections": "Выбор заполнения",
    "fill_copies": "Копии заполнения",
    "table_key": "Таблица",
    "builtin_key": "Системное имя",
    "options": "Варианты",
    "archived": "В архиве",
    "fill": "Заполнение",
}

TRUNCATED_KEY = "_truncated"
BYTES_KEY = "_bytes"

# Текст вместо значения, которое нельзя безопасно напечатать: маска оказалась не
# строкой или снимок принёс тип, которого в JSON не бывает. Печатать такое через
# `str()` нельзя — вложенные ключи маски могут раскрыть отпечаток или само
# значение, — поэтому явный маркер вместо догадки.
HIDDEN_VALUE_TEXT = "значение скрыто"

# Значение снимка — строка, поэтому форма распознаётся по ней, а не по типу:
# отдельного признака типа в снимке нет. UTC-строку в московское время
# переводим явно — «считается UTC» без перевода дало бы неверный час.
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DATETIME_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::(\d{2}))?(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?$"
)


def _strip_fingerprints(payload: Any) -> Any:
    """Убрать отпечатки из вложенных словарей перед печатью JSON.

    Отпечаток (`fp`) не раскрывает значение, но и в текст «было → стало» он не
    входит: пользователю он ничего не говорит, а утечка подбираемого хеша —
    лишний риск.
    """
    if isinstance(payload, dict):
        return {
            key: _strip_fingerprints(value)
            for key, value in payload.items()
            if key != FINGERPRINT_KEY
        }
    if isinstance(payload, list):
        return [_strip_fingerprints(item) for item in payload]
    return payload


def _format_datetime(value: datetime) -> str:
    moment = value.replace(tzinfo=UTC) if value.tzinfo is None else value
    return moment.astimezone(JOURNAL_ZONE).strftime("%d.%m.%Y %H:%M МСК")


def format_value(value: Any) -> str:
    """Значение снимка → текст для пары «было → стало».

    Ветки ровно те, что в постановке: пусто, да/нет, маска, скрытый свободный
    текст, несохранённое значение, дата, момент и компактный JSON. Отпечаток не
    попадает ни в одну ветку.
    """
    if value is None or value == "":
        return "пусто"
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    if isinstance(value, dict):
        if MASKED_KEY in value:
            masked = value[MASKED_KEY]
            if masked == FREE_TEXT_MARK and LENGTH_KEY in value:
                return f"текст скрыт, {value[LENGTH_KEY]} символов"
            # Маска по контракту — строка. Нестрока означает смену политики
            # маскирования: печатать её содержимое (вложенные ключи, `fp`) нельзя,
            # а перебирать структуру наугад — тем более. Честный маркер лучше.
            if not isinstance(masked, str):
                return HIDDEN_VALUE_TEXT
            return masked
        if value.get(TRUNCATED_KEY) is True:
            return f"значение не сохранено, {value.get(BYTES_KEY, 0)} байт"
        return json.dumps(
            _strip_fingerprints(value),
            ensure_ascii=False,
            default=str,
            separators=(",", ":"),
        )
    if isinstance(value, list):
        return json.dumps(
            _strip_fingerprints(value),
            ensure_ascii=False,
            default=str,
            separators=(",", ":"),
        )
    if isinstance(value, datetime):
        return _format_datetime(value)
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, str):
        if _DATE_RE.match(value):
            try:
                return date.fromisoformat(value).strftime("%d.%m.%Y")
            except ValueError:
                pass
        elif _DATETIME_RE.match(value):
            try:
                moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                pass
            else:
                return _format_datetime(moment)
        return value
    # Снимок хранится в JSON-колонке, на записи проходит `_json_safe`, поэтому
    # сюда доходят только JSON-скаляры. Число печатаем как есть; всё остальное —
    # тип, которого в снимке быть не должно: не угадываем его `str()`, а честно
    # показываем маркер, чтобы случайный объект не вылил содержимое в журнал.
    if isinstance(value, (int, float)):
        return str(value)
    return HIDDEN_VALUE_TEXT


def humanize_changes(changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Дописать записям снимка подписи и тексты, не трогая прежние ключи.

    Элемент без `field` — это хвост `{"_omitted": N}`, а не изменение: он
    возвращается как есть, без новых ключей. Порядок записей сохраняется.
    """
    humanized: list[dict[str, Any]] = []
    for record in changes:
        if "field" not in record:
            humanized.append(dict(record))
            continue
        entity = str(record.get("entity", ""))
        field = str(record["field"])
        humanized.append(
            {
                **record,
                "entity_title": TABLE_TITLES.get(entity, entity),
                "field_title": FIELD_TITLES.get(field, field),
                "old_text": format_value(record.get("old")),
                "new_text": format_value(record.get("new")),
            }
        )
    return humanized
