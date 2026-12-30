"""CLI резервных копий БД: выгрузка дампов в S3 и ротация.

Запускается ВНУТРИ контейнера `api` — там boto3 и ключи S3 из `.env` сервера;
сам дамп снимается снаружи (`docker exec db pg_dump`) и приходит сюда файлом:

    python -m app.backup_cli check
    python -m app.backup_cli upload /tmp/crm_20261103_030000.dump crm_20261103_030000.dump
    python -m app.backup_cli upload /tmp/crm_db.dump crm_db_20261103_030000.dump backup/crm-db
    python -m app.backup_cli rotate backup/db 10
    python -m app.backup_cli rotate backup/crm-db 10

`check` печатает класс хранилища, `S3_ENV` и префикс среды из настроек и
отказывает, если пишем не в S3, если среда не `prod` или если боевой префикс
пуст либо совпадает с тестовым: при `S3_ENV=test` дамп уехал бы в тестовый
префикс, а при выключенном S3 — в локальный каталог `uploads`, то есть на тот
же сервер, с которого его и снимали.

Дампов два вида: основной базы `crm_ГГГГММДД_ЧЧММСС.dump` и базы CRM
`crm_db_ГГГГММДД_ЧЧММСС.dump`. `upload` кладёт файл под ключ
`<папка>/<имя>` внутри префикса среды; папка — необязательный третий аргумент,
по умолчанию `backup/db` (основная база), CRM передаёт `backup/crm-db`. Так
основной дамп лёг бы в `<префикс>/backup/db/crm_20261103_030000.dump`, а
CRM — в `<префикс>/backup/crm-db/crm_db_20261103_030000.dump`.

`rotate` оставляет `keep` самых новых дампов в своей папке и удаляет
остальные. Ротация идёт по папкам (`backup/db` — основная база,
`backup/crm-db` — CRM), поэтому один вид дампа не вытесняет другой.

Имена объектов — часть контракта с `.github/workflows/backup-db.yml`: оба
шаблона лексикографически сортируются в том же порядке, что и по времени,
поэтому ротации не нужны ни даты объектов, ни их метаданные. Всё, что под
шаблон не подходит, ротация не трогает никогда: под префиксом среды лежат ещё
и файлы пользователей (`<ГГГГ-ММ-ДД>/<uuid>.xlsx`).
"""

import re
import sys
from collections.abc import Sequence
from pathlib import Path

from app.config import get_settings
from app.storage import S3Storage, Storage, StorageError, get_storage

# Папки дампов внутри префикса среды: основная база (`backup/db` — она же
# `BACKUP_FOLDER`, папка по умолчанию для `upload`) и её `crm-db`
# (`backup/crm-db`, его передаёт CRM-цепочка workflow). У каждой своя ротация,
# поэтому один вид дампа не вытесняет другой.
BACKUP_FOLDER = "backup/db"
# Ротация работает только внутри `backup/`: защита от `list_folder("")`, который
# вернул бы весь префикс с файлами пользователей, и от удаления этих файлов.
BACKUP_ROOT = "backup/"
# Префикс боевой среды. Дамп содержит персональные данные, и тестовый префикс —
# не место для боевой копии. Сам префикс — настройка (`S3_PREFIX_PROD`), а не
# константа: сравнение с литералом врало бы, как только префикс переопределят.
# Шаблон имени дампа: `crm_20261103_030000.dump` (основная база) или
# `crm_db_20261103_030000.dump` (база CRM).
DUMP_NAME = re.compile(r"^(?:crm|crm_db)_\d{8}_\d{6}\.dump$")


class BackupError(Exception):
    """Отказ CLI: аргументы не те или хранилище не годится для бэкапа."""


def _is_dump_in(folder: str, key: str) -> bool:
    """Дамп ли это `keep`-кандидат: лежит прямо в folder и назван по шаблону.

    Прямо — потому что `list_folder` локального хранилища обходит каталог
    рекурсивно; вложенные папки ротации не принадлежат.
    """
    parent, _, name = key.rpartition("/")
    return parent == folder and bool(DUMP_NAME.match(name))


def check_backup_storage(storage: Storage, *, env: str, prefix: str, test_prefix: str) -> str:
    """Проверяет, что бэкап уйдёт в S3 и в боевой префикс. Возвращает описание.

    Проверяются НАСТРОЙКИ приложения (`S3_ENV`, `S3_PREFIX_PROD`,
    `S3_PREFIX_TEST`), а не константа: `S3_PREFIX_PROD` объявлен
    переопределяемым, и сравнение с зашитым литералом отказывало бы на
    правильной настройке. «Нельзя в тестовый префикс» обеспечивается сравнением
    боевого префикса с тестовым, «нельзя в корень бакета» — отказом на пустой.

    Отказ, а не предупреждение: `::warning::` в Vahta был нужен, потому что там
    бэкап снимался и на первом деплое, когда базы ещё нет. Здесь «первого
    деплоя» нет — бэкап запускается по расписанию на давно работающем стенде,
    и неподходящее хранилище означает, что копия не уехала за пределы сервера.
    """
    if not isinstance(storage, S3Storage):
        raise BackupError(
            f"хранилище — {type(storage).__name__}, а не S3Storage: S3 выключен "
            "(пусты S3_BUCKET или ключи активной среды в .env сервера). Бэкап "
            "остался бы на том же диске, с которого снят"
        )
    if env != "prod":
        raise BackupError(
            f"S3_ENV={env!r}, а боевой бэкап снимается только при S3_ENV=prod: "
            f"при S3_ENV=test дамп уехал бы в {test_prefix!r}"
        )
    if not prefix.strip():
        raise BackupError(
            "префикс боевой среды пуст: задайте S3_PREFIX_PROD в .env сервера — "
            "иначе дамп лёг бы в корень бакета"
        )
    if prefix.strip() == test_prefix.strip():
        raise BackupError(
            f"префикс боевой среды совпадает с тестовым {test_prefix!r}: "
            "дамп с персональными данными уехал бы в тестовый префикс"
        )
    return f"Хранилище: {type(storage).__name__}, S3_ENV={env}, префикс: {prefix}"


def _backup_folder(folder: str) -> str:
    """Нормализует папку дампов и не пускает её за пределы `backup/`.

    И `upload`, и `rotate` пишут и удаляют только копии БД: под префиксом среды
    лежат ещё и файлы пользователей, и папка вне `backup/` означала бы их потерю.
    """
    normalized = str(folder).strip().strip("/")
    if not normalized.startswith(BACKUP_ROOT):
        raise BackupError(
            f"папка {folder!r} вне {BACKUP_ROOT!r}: ротация и выгрузка трогают только "
            "копии БД, а не файлы пользователей под префиксом среды"
        )
    return normalized


def upload(
    storage: Storage,
    local_path: str | Path,
    name: str,
    folder: str = BACKUP_FOLDER,
) -> str:
    """Выгружает локальный файл под ключ `<папка>/<name>`. Возвращает ключ.

    Папка по умолчанию — `backup/db` (основная база); CRM передаёт
    `backup/crm-db`. Подходят имена обоих видов: `crm_…` и `crm_db_…`.
    """
    if not DUMP_NAME.match(name):
        raise BackupError(
            f"имя дампа {name!r} не подходит под шаблон "
            "crm_ГГГГММДД_ЧЧММСС.dump или crm_db_ГГГГММДД_ЧЧММСС.dump: "
            "такие объекты ротация не отличит от файлов пользователей"
        )
    normalized = _backup_folder(folder)
    path = Path(local_path)
    try:
        data = path.read_bytes()
    except OSError as e:
        raise BackupError(f"не удалось прочитать дамп {path}: {e.strerror or e}") from e
    return storage.put_raw(data, f"{normalized}/{name}")


def rotate(storage: Storage, folder: str, keep: int) -> list[str]:
    """Оставляет `keep` самых новых дампов в `folder`, остальные удаляет.

    Возвращает список удалённых ключей в порядке удаления (от старых к новым).
    «Самый новый» — лексикографически наибольшее имя: оба вида
    (`crm_ГГГГММДД_ЧЧММСС` и `crm_db_ГГГГММДД_ЧЧММСС`) сортируются по времени;
    ротация идёт по папкам, поэтому `backup/db` и `backup/crm-db` не вытесняют
    друг друга. Файлы, не подходящие под шаблон, не удаляются.
    """
    normalized = _backup_folder(folder)
    if keep < 1:
        raise BackupError(
            f"keep={keep}: оставлять меньше одного дампа нельзя — это удаление всех копий"
        )
    keys = sorted(k for k in storage.list_folder(normalized) if _is_dump_in(normalized, k))
    removed: list[str] = []
    for key in keys[:-keep]:
        storage.delete(key)
        removed.append(key)
    return removed


def _parse_keep(raw: str) -> int:
    """Разбирает `keep` из аргумента: нечисло — отказ, а не traceback."""
    try:
        return int(raw)
    except ValueError as e:
        raise BackupError(f"keep={raw!r} — не число") from e


def run(argv: Sequence[str], storage: Storage, *, env: str, prefix: str, test_prefix: str) -> int:
    """Выполняет команду и возвращает код выхода. Ошибки — одной строкой в stderr.

    Хранилище и настройки префиксов приходят аргументами, а не читаются здесь из
    `get_settings()`: юнит-тест подаёт `LocalStorage(tmp_path)` и не поднимает
    приложение.
    """
    try:
        if list(argv) == ["check"]:
            print(check_backup_storage(storage, env=env, prefix=prefix, test_prefix=test_prefix))
            return 0
        if len(argv) in (3, 4) and argv[0] == "upload":
            folder = argv[3] if len(argv) == 4 else BACKUP_FOLDER
            key = upload(storage, argv[1], argv[2], folder)
            print(f"OK: выгружен {key}")
            return 0
        if len(argv) == 3 and argv[0] == "rotate":
            keep = _parse_keep(argv[2])
            removed = rotate(storage, argv[1], keep)
            for key in removed:
                print(f"удалён {key}")
            print(f"Ротация: удалено {len(removed)}, оставлено не больше {keep}")
            return 0
        raise BackupError(
            "неизвестная команда: нужна одна из 'check', 'upload <путь> <имя> [папка]', "
            "'rotate <папка> <keep>'"
        )
    except (BackupError, StorageError) as e:
        # Одна строка вместо traceback: в логе Actions он занимает сотню строк и
        # прячет причину, а `set -e` на сервере всё равно валит job по коду 1.
        print(f"ОШИБКА: {e}", file=sys.stderr)
        return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа `python -m app.backup_cli`: хранилище и префиксы из настроек."""
    args = list(sys.argv[1:] if argv is None else argv)
    settings = get_settings()
    return run(
        args,
        get_storage(),
        env=settings.s3_env,
        prefix=settings.s3_prefix,
        test_prefix=settings.s3_prefix_test,
    )


if __name__ == "__main__":
    sys.exit(main())
