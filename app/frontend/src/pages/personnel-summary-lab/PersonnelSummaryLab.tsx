import { useEffect, useState } from 'react';
import house from '../../assets/dorm-house.svg';
import { formatDate } from '../../workspace/dashboard/dates';
import { DormitoryPeriod } from '../../workspace/dormitories/DormitoryPeriod';
import { PersonnelBlockIcon } from '../../workspace/personnel/PersonnelBlockIcon';
import { SummaryTiles } from '../../workspace/personnel/PersonnelSummary';
import { WorkspaceIcon } from '../../workspace/WorkspaceIcon';
import p from '../../workspace/personnel/Personnel.module.css';
import w from '../../workspace/personnel/PersonnelWorkspace.module.css';
import { dorms, example, month, today } from './demo';
import type { Example } from './demo';
import s from './PersonnelSummaryLab.module.css';

const variants = [
  { title: 'Карточки с иконками', style: s.icons },
  { title: 'Компактная строка', style: s.strip },
  { title: 'Цветные карточки', style: s.colors },
  { title: 'По срокам', style: s.grouped },
  { title: 'С динамикой', style: '' },
];

function SymbolFor({ index }: { index: number }) {
  switch (index) {
    case 0:
      return <PersonnelBlockIcon name="residents" />;
    case 1:
      return <WorkspaceIcon name="people" />;
    case 2:
      return <PersonnelBlockIcon name="plans" />;
    case 3:
      return <WorkspaceIcon name="bed" />;
    default:
      return <PersonnelBlockIcon name="ending" />;
  }
}

function Summary({ data, variant }: { data: Example; variant: number }) {
  if (variant === 5)
    return (
      <SummaryTiles
        metrics={data.metrics.map((metric) => ({
          ...metric,
          value: metric.series.length ? metric.value : null,
        }))}
      />
    );
  return (
    <div
      className={`${s.summary} ${variants[variant - 1].style}`}
      role="group"
      aria-label={variants[variant - 1].title}
    >
      {data.metrics.map(({ label, value, series }, index) => (
        <div className={s.tile} key={label}>
          {(variant === 1 || variant === 3) && (
            <span className={s.symbol}>
              <SymbolFor index={index} />
            </span>
          )}
          <span className={s.label}>{label}</span>
          <strong>{series.length ? value : '—'}</strong>
          {variant === 4 && index === 0 && <img src={house} alt="" />}
        </div>
      ))}
    </div>
  );
}

function SurfaceHeader() {
  return (
    <>
      <div className={`${p.heading} ${w.heading}`}>
        <div>
          <span className={`${p.eyebrow} ${w.eyebrow}`}>ЛЮДИ И ИХ ИСТОРИЯ</span>
          <h1>Персонал</h1>
          <p>Проживание, вахты и контакты — в одном месте.</p>
        </div>
        <div className={`${p.actions} ${s.static}`} aria-hidden="true">
          <span className="btn btn--ghost btn--compact">
            <PersonnelBlockIcon name="settings" /> Настройки
          </span>
          <span className="btn btn--ghost btn--compact">Импорт из Excel</span>
          <span className="btn btn--primary btn--compact">Добавить сотрудника</span>
          <span className="btn btn--primary btn--compact">
            <PersonnelBlockIcon name="plus" /> Добавить блок
          </span>
        </div>
      </div>
      <div className={s.tabs}>
        <strong>Рабочая поверхность</strong>
        <span>Сотрудники</span>
        <span>План заездов</span>
      </div>
    </>
  );
}

function SurfaceBlocks({ data, scope }: { data: Example; scope: string }) {
  const total = data.upcoming.reduce((n, d) => n + d.sent, 0);
  return (
    <div className={w.grid}>
      {(['plans', 'residents'] as const).map((kind) => (
        <section key={kind} className={w.card}>
          <div className={w.cardIntro}>
            <div className={w.cardHead}>
              <span className={w.typeIcon}>
                <PersonnelBlockIcon name={kind} />
              </span>
              <div>
                <h2>{kind === 'plans' ? 'План заездов' : 'Проживающий персонал'}</h2>
                <p>
                  {scope || 'Все общежития'}
                  {kind === 'plans' && ' · 7 дн.'}
                </p>
              </div>
              <span className={s.setting}>
                <PersonnelBlockIcon name="settings" />
              </span>
            </div>
            <div className={w.visualSummary}>
              <div className={w.metric}>
                <strong>{kind === 'plans' ? total : data.residents}</strong>
                <span>{kind === 'plans' ? 'Ожидаются за 7 дней' : 'Проживают сейчас'}</span>
              </div>
              {kind === 'plans' ? (
                <div className={w.bars}>
                  {data.upcoming.map((day) => (
                    <div key={day.date}>
                      <span>{day.sent}</span>
                      <div className={w.barTrack}>
                        <i
                          style={{
                            height: `${(100 * day.sent) / Math.max(...data.upcoming.map((d) => d.sent), 1)}%`,
                          }}
                        />
                      </div>
                      <span>{day.date.slice(-2)}</span>
                    </div>
                  ))}
                </div>
              ) : (
                <div className={s.avatars} aria-hidden="true">
                  <WorkspaceIcon name="people" />
                </div>
              )}
            </div>
          </div>
        </section>
      ))}
    </div>
  );
}

function activeVariant() {
  const id = Number(window.location.hash.slice(1));
  return Number.isInteger(id) && variants[id - 1] ? id : 0;
}

export function PersonnelSummaryLab() {
  const [variant, setVariant] = useState(activeVariant);
  const [scope, setScope] = useState('');
  const [range, setRange] = useState(month);
  const data = example(scope, range);
  useEffect(() => {
    const changed = () => {
      setVariant(activeVariant());
      window.scrollTo({ top: 0, behavior: 'instant' });
    };
    window.addEventListener('hashchange', changed);
    return () => window.removeEventListener('hashchange', changed);
  }, []);

  return (
    <div className={s.page}>
      <header className={s.bar}>
        <div className={s.wrap}>
          <div className={s.brand}>
            <span>
              <PersonnelBlockIcon name="residents" />
            </span>
            Домовой
            <small>
              {variant
                ? `Вариант ${variant} · ${variants[variant - 1].title}`
                : 'Тестовая страница'}
            </small>
          </div>
          <nav aria-label="Варианты сводки">
            <a href="#all" aria-current={!variant ? 'page' : undefined}>
              Сравнить все
            </a>
            {variants.map(({ title }, i) => (
              <a
                key={title}
                href={`#${i + 1}`}
                title={title}
                aria-label={`Вариант ${i + 1}. ${title}`}
                aria-current={variant === i + 1 ? 'page' : undefined}
              >
                {i + 1}
              </a>
            ))}
          </nav>
        </div>
      </header>
      <main className={s.wrap}>
        <div className={w.surface}>
          {variant ? (
            <SurfaceHeader />
          ) : (
            <div className={s.intro}>
              <h1>Сводка персонала</h1>
              <p>Выберите вариант, чтобы увидеть его на рабочей поверхности.</p>
            </div>
          )}
          <div className={`${p.toolbar} ${w.toolbar}`}>
            <div className={p.actions}>
              <label>
                Общежитие
                <select value={scope} onChange={(e) => setScope(e.target.value)}>
                  <option value="">Все общежития</option>
                  {dorms.map((d) => (
                    <option key={d}>{d}</option>
                  ))}
                </select>
              </label>
              <DormitoryPeriod
                mode="range"
                range={range}
                onChange={setRange}
                label="Период персонала"
                resetRange={month}
              />
            </div>
            <span className={s.sample}>Пример на {formatDate(today)}</span>
          </div>
          {(range.from < month.from || range.to > month.to) && (
            <p className={s.note} role="status">
              В примере есть данные только за декабрь 2026 года.
            </p>
          )}
          {variant ? (
            <>
              <Summary variant={variant} data={data} />
              {variant === 5 && (
                <p className={s.note}>
                  Графики показывают значения по дням за выбранный период. Для текущих показателей
                  взяты последние семь дней.
                </p>
              )}
              <div className={s.count}>5 / 20 блоков</div>
              <SurfaceBlocks data={data} scope={scope} />
            </>
          ) : (
            <div className={s.gallery}>
              {variants.map(({ title }, i) => (
                <a
                  className={s.example}
                  key={title}
                  href={`#${i + 1}`}
                  aria-label={`Показать вариант ${i + 1} «${title}» на рабочей поверхности`}
                >
                  <div className={s.option}>
                    <h2>
                      <span>{i + 1}</span> {title}
                    </h2>
                    <span>
                      На рабочей поверхности <PersonnelBlockIcon name="arrow" />
                    </span>
                  </div>
                  <Summary variant={i + 1} data={data} />
                </a>
              ))}
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
