"""Логическая уникальность `users.email`: индекс по `lower(trim(email))` и нормализация.

Email в проекте — логин, а обычный уникальный индекс по колонке различает
регистр: `Legacy@Example.COM` и `legacy@example.com` — две строки для базы, но
один адрес для человека. Второй из них войти не может вообще: вход нормализует
введённый адрес в нижний регистр, а хранимое значение — нет (#277).

Ревизия делает две вещи:

1. приводит уже существующие адреса к канонической форме `normalize_email`
   (`strip().lower()`) — той, в которой их хранят все пути записи приложения;
2. заводит функциональный уникальный индекс `ux_users_email_lower`
   на `lower(trim(email))` — тот же, что объявлен в модели
   (`app/models/user.py`).

`trim` в индексе обязателен так же, как `lower`: строка `" Legacy@Example.COM "`
без него осталась бы нерабочим логином и прошла бы уникальным индексом рядом с
`legacy@example.com` — та же дыра, только для пробелов.

**Дубли и почему ревизия их не «чинит» сама.** Строки, различающиеся только
регистром, — это две разные учётные записи с двумя разными паролями. Слить их
или переименовать одну без человека нельзя: такая правка меняет логин и
отвязывает пароль. Поэтому `upgrade()` сначала ищет такие группы и, если они
есть, падает с их списком (`id` и исходный адрес) — база остаётся нетронутой,
деплой останавливается до решения человека. Ответ на вопрос «есть ли дубли в
проде» — этот список в логе `alembic upgrade`: пустой значит «дублей нет».

**Откат** удаляет только индекс: значения остаются в нижнем регистре, потому
что это и есть каноническая форма адреса; вернуть прежний регистр нечем.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0086_users_email_lower_unique"
down_revision: str | None = "0085_standard_add_row"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# То же имя, что в модели: `EMAIL_LOWER_INDEX` в `app/models/user.py`.
INDEX_NAME = "ux_users_email_lower"

USERS = sa.table(
    "users",
    sa.column("id", sa.Integer),
    sa.column("email", sa.String),
)


def duplicate_addresses(connection: sa.Connection) -> dict[str, list[tuple[int, str]]]:
    """Группы адресов, совпадающих в канонической форме: `lower(trim(email))` → строки.

    Это и есть запрос-проверка из постановки
    (`group by lower(email) having count(*) > 1`), только выполненный через
    SQLAlchemy и с той же нормализацией, что и остальная задача: `strip().lower()`.
    Без `strip` историческая строка `" Legacy@Example.COM "` не нашлась бы рядом
    с `legacy@example.com`.
    """
    groups: dict[str, list[tuple[int, str]]] = {}
    for row in connection.execute(sa.select(USERS.c.id, USERS.c.email)):
        groups.setdefault(row.email.strip().lower(), []).append((row.id, row.email))
    return {address: rows for address, rows in groups.items() if len(rows) > 1}


def describe(duplicates: dict[str, list[tuple[int, str]]]) -> str:
    """Строка для ошибки: адрес и учётные записи, которые его делят."""
    return "; ".join(
        f"{address}: " + ", ".join(f"id={user_id} ({email})" for user_id, email in rows)
        for address, rows in sorted(duplicates.items())
    )


def upgrade() -> None:
    """Нормализовать существующие адреса и запретить регистровый дубль."""
    connection = op.get_bind()

    duplicates = duplicate_addresses(connection)
    if duplicates:
        raise RuntimeError(
            "users.email: адрес занят учётными записями, различающимися только "
            "регистром. Миграция останавливается, чтобы не менять логин и пароль "
            "без решения человека. Разберите строки вручную, затем повторите "
            "alembic upgrade head. Найдено: " + describe(duplicates)
        )

    # Только те строки, где нормализация что-то меняет: лишних UPDATE нет.
    canonical = sa.func.trim(sa.func.lower(USERS.c.email))
    connection.execute(
        USERS.update().where(USERS.c.email != canonical).values(email=canonical)
    )

    op.create_index(INDEX_NAME, "users", [sa.text("lower(trim(email))")], unique=True)


def downgrade() -> None:
    """Снять функциональный индекс. Значения остаются нормализованными."""
    op.drop_index(INDEX_NAME, table_name="users")
