"""Модель пользователя."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    ColumnElement,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.models.base import Base

# Имя функционального уникального индекса. Оно же — в ревизии
# `0086_users_email_lower_unique`, которая заводит индекс на живой базе.
EMAIL_LOWER_INDEX = "ux_users_email_lower"


def normalize_email(email: str) -> str:
    """Единая форма адреса: без пробелов по краям и в нижнем регистре.

    Email в проекте — логин, поэтому хранить и сравнивать его в разном регистре
    нельзя. Функция живёт в модели, а не в схемах: её используют и запись
    (`User._normalize_email_value`), и поиск (`email_condition`), а модель не
    может импортировать схемы — те уже импортируют модель через `app.consent`.
    `app.schemas.user` реэкспортирует её, чтобы прежние импорты не менялись.
    """
    return email.strip().lower()


def email_condition(email: str) -> ColumnElement[bool]:
    """Условие «пользователь с таким адресом» без учёта регистра.

    Выражение `lower(trim(users.email)) = <нормализованный адрес>` — ровно то,
    по чему построен уникальный индекс `ux_users_email_lower`, поэтому поиск идёт
    по индексу. `trim` нужен ровно так же, как `lower`: историческая строка вида
    `" Legacy@Example.COM "` записана в обход нормализации, и сравнение без
    `trim` её не найдёт (#277).
    """
    return func.lower(func.trim(User.email)) == normalize_email(email)


class User(Base):
    """Учётная запись.

    Email хранится в нормализованном виде (без регистра): запись через модель
    нормализует валидатор `_normalize_email_value`, а логический дубль
    (`Ivan@Example.com` при занятом `ivan@example.com`) не пускает
    функциональный уникальный индекс `ux_users_email_lower`. Обычный
    уникальный индекс по колонке остаётся: он различает регистр и сам по себе
    такой дубль пропускал.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    # Организация, от имени которой работает пользователь. Nullable намеренно:
    # колонка необязательна для строк, которых задача ещё не касалась, а сама
    # организация выдаётся активацией кабинета. `SET NULL` — чтобы удаление
    # организации не уносило пользователя.
    active_organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Конец пробного периода: заполняется активацией кабинета. NULL или прошлое
    # при отсутствии тарифа = пробный период истёк (см. `app.trial`).
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Согласие на обработку персональных данных: момент, код документа и снимок
    # его редакции. Nullable намеренно — этим и выражается «согласия нет»:
    # у пользователей, заведённых до появления согласия, все три поля пусты.
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consent_document_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    consent_document_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Принятие правил использования платформой — вторая пара рядом с согласием:
    # правила и согласие на обработку данных это два разных документа и два
    # разных чекбокса, поэтому и учёт у них раздельный. Nullable намеренно:
    # `terms_accepted_at IS NULL` и есть «правила не приняты» — у пользователей,
    # заведённых до этой задачи, а также у приглашённых, если они ещё не
    # активировали кабинет. Backfill не делается: принятия, которого не было,
    # записать нечем.
    terms_accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    terms_document_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    terms_document_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    @validates("email")
    def _normalize_email_value(self, key: str, value: str) -> str:
        """Запись адреса только в нормализованном виде — на любом пути записи.

        Валидатор срабатывает при присваивании атрибута, а не при загрузке
        строки из базы: уже записанное значение в другом регистре он не
        переписывает. Такие строки находит поиск (`email_condition`) и
        нормализует миграция `0086_users_email_lower_unique`. `key` не
        используется, но обязателен по сигнатуре.
        """
        return normalize_email(value)


# Индекс объявлен после класса: у `MappedColumn` нет выражения, а у
# `InstrumentedAttribute` оно есть, и `lower(trim(users.email))` собирается из него.
Index(EMAIL_LOWER_INDEX, func.lower(func.trim(User.email)), unique=True)
