"""Сводка рабочей поверхности. В браузер уходят только числа и точки графиков."""

from calendar import monthrange
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.models.inflow import PersonnelInflow
from app.models.resident import Resident, ResidentHistory


def period_metric(counts: Counter[date], start: date, end: date) -> dict[str, Any]:
    # На больших диапазонах объединяем соседние дни. Число точек ограничено
    # шириной графика, итог остаётся точным даже за несколько лет.
    days = max(0, (end - start).days + 1)
    width = max(1, (days + 95) // 96)
    series = [0] * ((days + width - 1) // width)
    for day, count in counts.items():
        if start <= day <= end:
            series[(day - start).days // width] += count
    return {"value": sum(series), "series": series}


def settlements(db: Session, ids: set[int], start: date, end: date) -> Counter[date]:
    counts: Counter[date] = Counter()
    if not ids or start > end:
        return counts
    # «Приехал» создаёт только строку притока. Заселение подтверждено действием
    # «Заселить». Последующий выезд его не отменяет, а отмена заселения снимает.
    inflow = PersonnelInflow
    scope = (inflow.dormitory_id.in_(ids), inflow.processed_as == "residents")
    for day, total in db.execute(
        select(inflow.settlement_date, func.count())
        .where(*scope, inflow.settlement_date.between(start, end))
        .group_by(inflow.settlement_date)
    ):
        if day:
            counts[day] = total
    # У старых записей без даты есть момент подтверждения в UTC.
    moscow = ZoneInfo("Europe/Moscow")
    stop = datetime.combine(end + timedelta(days=1), time.min, moscow).astimezone(UTC)
    undated = select(inflow.processed_at).where(
        *scope, inflow.settlement_date.is_(None), inflow.processed_at < stop
    )
    if start > date.min:
        begin = datetime.combine(start, time.min, moscow).astimezone(UTC)
        undated = undated.where(inflow.processed_at >= begin)
    for stamp in db.scalars(undated):
        if stamp:
            aware = stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
            counts[aware.astimezone(moscow).date()] += 1
    return counts


def resident_series(
    db: Session,
    ids: set[int],
    dates: list[date],
    roots: dict[str, str],
    current: set[str],
    foreign: frozenset[str],
    since: date,
) -> tuple[list[int], list[int]]:
    # Текущий состав и даты вахт считаем по карточкам, как и список сотрудников.
    # Хостел мог измениться посреди недели. Соседние периоды не удваивают человека.
    residents: dict[date, set[str | int]] = {
        day: set() for day in dates if since <= day < dates[-1]
    }
    endings: dict[date, set[str]] = {day: set() for day in dates}
    linked: dict[int, str] = {}
    if ids:
        for row_id, employee, start, end in db.execute(
            select(
                Resident.id, Resident.employee_id, Resident.history_started_on, Resident.shift_end
            ).where(Resident.dormitory_id.in_(ids), Resident.employee_id.is_not(None))
        ):
            root = roots.get(employee) if employee else None
            if root is None or root not in current:
                continue
            linked[row_id] = root
            for day, people in residents.items():
                if start is None or start <= day:
                    people.add(root)
            if end is not None and end in endings:
                endings[end].add(root)
    if ids and residents:
        history = ResidentHistory
        for row_id, employee, opened, closed in db.execute(
            select(
                history.resident_id, PersonnelInflow.employee_id, history.starts_on, history.ends_on
            )
            .outerjoin(
                PersonnelInflow,
                and_(
                    PersonnelInflow.dormitory_id == history.dormitory_id,
                    PersonnelInflow.processed_as == "residents",
                    PersonnelInflow.processed_row_id == history.resident_id,
                ),
            )
            .where(
                history.dormitory_id.in_(ids),
                history.starts_on < dates[-1],
                history.ends_on > min(residents),
            )
        ):
            root = linked.get(row_id) or (roots.get(employee) if employee else None)
            if root and root in foreign:
                continue
            for day, people in residents.items():
                if opened <= day < closed:
                    people.add(root or row_id)
    return [*(len(people) for people in residents.values()), len(current)], [
        len(people) for people in endings.values()
    ]


def workspace_summary(
    db: Session,
    *,
    day: date,
    period: tuple[str, str] | None,
    history_since: dict[int, date],
    roots: dict[str, str],
    foreign: frozenset[str],
    current: set[str],
    arrivals: list[dict[str, Any]],
) -> dict[str, Any]:
    ids = set(history_since)
    if period:
        start, end = date.fromisoformat(period[0]), date.fromisoformat(period[1])
    else:
        start, end = day.replace(day=1), day.replace(day=monthrange(day.year, day.month)[1])
    recent = [day - timedelta(days=i) for i in range(6, -1, -1)]
    residents, endings = resident_series(
        db, ids, recent, roots, current, foreign, min(history_since.values(), default=day)
    )
    directed: Counter[date] = Counter()
    for plan in arrivals:
        if plan["dormitory_id"] not in ids:
            continue
        planned = date.fromisoformat(plan["date"])
        if start <= planned <= end or recent[0] <= planned <= day:
            # Перенесённые строки уже исключены из активного плана.
            excluded = sum(
                visit["status"] in ("cancelled", "no_show") for visit in plan["workflow"].values()
            )
            directed[planned] += plan["count"] - excluded
    through = min(day, end)
    settled = settlements(db, ids, start, through)
    return {
        "residents": {"value": len(current), "series": residents},
        "directed": period_metric(directed, start, end),
        "directed_today": {"value": directed[day], "series": [directed[d] for d in recent]},
        "settled": period_metric(settled, start, through),
        "ending_today": {"value": endings[-1], "series": endings},
    }
