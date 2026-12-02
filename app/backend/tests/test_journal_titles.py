"""Подписи и тексты снимка журнала: `format_value` и `humanize_changes`.

Проверяется ровно контракт постановки: тексты значений, маскирование без утечки
отпечатка, незнакомое поле кодом, хвост `_omitted` без новых ключей и сторожевой
тест словаря по колонкам моделей.
"""

from typing import Any, cast

from app.journal_titles import FIELD_TITLES, TABLE_TITLES, format_value, humanize_changes
from app.models import Base


def test_empty_values_read_as_pusto() -> None:
    assert format_value(None) == "пусто"
    assert format_value("") == "пусто"


def test_booleans_read_as_da_and_net() -> None:
    assert format_value(True) == "Да"
    assert format_value(False) == "Нет"


def test_masked_value_shows_only_the_mask() -> None:
    masked = {"_masked": "+7***22", "fp": "deadbeefcafe0001"}
    assert format_value(masked) == "+7***22"


def test_free_text_shows_length_not_content() -> None:
    value = {"_masked": "free_text", "length": 12, "fp": "deadbeefcafe0002"}
    assert format_value(value) == "текст скрыт, 12 символов"


def test_non_string_mask_hides_content_and_keys() -> None:
    # Политика маскирования сменилась и `_masked` стал словарём: печатать его
    # через `str()` нельзя — вложенные ключи и `fp` утекли бы в журнал.
    value = {
        "_masked": {"phone": "+7***22", "fp": "deadbeefcafe0007"},
        "fp": "deadbeefcafe0008",
    }

    rendered = format_value(value)

    assert rendered == "значение скрыто"
    assert "phone" not in rendered
    assert "deadbeefcafe0007" not in rendered
    assert "deadbeefcafe0008" not in rendered


def test_truncated_value_shows_bytes() -> None:
    assert format_value({"_truncated": True, "_bytes": 500}) == "значение не сохранено, 500 байт"


def test_dates_are_rendered_for_people() -> None:
    assert format_value("2026-03-14") == "14.03.2026"


def test_naive_datetime_is_utc_and_rendered_in_moscow() -> None:
    # Снимок отдаёт момент без таймзоны в UTC: 07:05 UTC — это 10:05 по Москве.
    assert format_value("2026-03-14T07:05") == "14.03.2026 10:05 МСК"
    assert format_value("2026-03-14T07:05:33") == "14.03.2026 10:05 МСК"


def test_aware_datetime_is_converted_to_moscow() -> None:
    assert format_value("2026-03-14T10:05:00+03:00") == "14.03.2026 10:05 МСК"


def test_nested_json_is_compact_and_has_no_fingerprint() -> None:
    value: dict[str, Any] = {"a": 1, "nested": {"fp": "deadbeefcafe0003", "b": "текст"}}
    rendered = format_value(value)
    assert rendered == '{"a":1,"nested":{"b":"текст"}}'
    assert "deadbeefcafe0003" not in rendered


def test_other_values_fall_back_to_str() -> None:
    assert format_value(42) == "42"
    assert format_value("просто текст") == "просто текст"


def test_non_json_value_shows_marker_instead_of_str() -> None:
    # В снимке таких значений нет (JSON-колонка + `_json_safe`), но если тип
    # просочится, `str()` напечатал бы содержимое объекта. Ожидаем маркер.
    value = object()

    assert format_value(value) == "значение скрыто"
    assert "object" not in format_value(value)


def test_fingerprint_never_reaches_any_text() -> None:
    fingerprint = "deadbeefcafe0004"
    values: list[Any] = [
        {"_masked": "И*** И***", "fp": fingerprint},
        {"_masked": "free_text", "length": 3, "fp": fingerprint},
        {"fp": fingerprint, "value": 1},
        [{"fp": fingerprint, "value": 1}],
    ]
    for value in values:
        assert fingerprint not in format_value(value)


def test_humanize_keeps_old_keys_and_adds_titles_and_texts() -> None:
    records: list[dict[str, Any]] = [
        {
            "entity": "organizations",
            "id": 7,
            "op": "update",
            "field": "inn",
            "old": "7701234567",
            "new": "7701234568",
        }
    ]

    [record] = humanize_changes(records)

    assert set(record) == {
        "entity",
        "id",
        "op",
        "field",
        "old",
        "new",
        "entity_title",
        "field_title",
        "old_text",
        "new_text",
    }
    assert record["entity_title"] == "Организация"
    assert record["field_title"] == "ИНН"
    assert record["old_text"] == "7701234567"
    assert record["new_text"] == "7701234568"
    # Прежние ключи остались нетронутыми.
    assert record["old"] == "7701234567"
    assert record["entity"] == "organizations"


def test_unknown_field_and_table_stay_codes() -> None:
    [record] = humanize_changes(
        [
            {
                "entity": "unknown_table",
                "id": 1,
                "op": "update",
                "field": "pass_series",
                "old": "1",
                "new": "2",
            }
        ]
    )

    assert record["entity_title"] == "unknown_table"
    assert record["field_title"] == "pass_series"


def test_omitted_entry_is_not_enriched_and_order_is_kept() -> None:
    records: list[dict[str, Any]] = [
        {
            "entity": "residents",
            "id": 3,
            "op": "update",
            "field": "full_name",
            "old": {"_masked": "И*** И***", "fp": "deadbeefcafe0005"},
            "new": {"_masked": "П*** П***", "fp": "deadbeefcafe0006"},
        },
        {"_omitted": 3},
    ]

    humanized = humanize_changes(records)

    assert humanized[1] == {"_omitted": 3}
    assert humanized[0]["entity_title"] == "Проживающий"
    assert humanized[0]["field_title"] == "ФИО"
    assert humanized[0]["old_text"] == "И*** И***"
    assert humanized[0]["new_text"] == "П*** П***"


def test_every_column_of_listed_tables_has_a_title() -> None:
    """Сторожевой тест словаря: у колонки таблицы из `TABLE_TITLES` есть подпись."""
    mappers = {str(cast(Any, mapper.local_table).name): mapper for mapper in Base.registry.mappers}
    missing = [
        f"{table}.{column.key}"
        for table in TABLE_TITLES
        if table in mappers
        for column in mappers[table].columns
        if column.key not in FIELD_TITLES
    ]

    assert set(TABLE_TITLES) <= set(mappers), "в TABLE_TITLES есть неизвестная модель"
    assert missing == []
