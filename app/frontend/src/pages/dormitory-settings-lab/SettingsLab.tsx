import { useEffect, useState } from 'react';
import { WorkspaceIcon } from '../../workspace/WorkspaceIcon';
import { PersonnelBlockIcon } from '../../workspace/personnel/PersonnelBlockIcon';
import { TableSettingsMatrix } from '../../workspace/dormitories/TableSettingsMatrix';
import styles from './SettingsLab.module.css';

const options = {
  undated: {
    label: 'Показывать записи без даты',
    description: 'Оставляет в таблице строки без даты заселения, когда выбран период.',
    icon: 'plans',
  },
  add: {
    label: 'Добавить строку',
    description: 'Показывает кнопку для ручного добавления записи.',
    icon: 'plus',
  },
  clear: {
    label: 'Очистить список',
    description: 'Показывает кнопку удаления всех строк вкладки после подтверждения.',
    icon: 'trash',
  },
  import: {
    label: 'Импорт данных по шаблону',
    description: 'Добавляет строки из Excel по шаблону с текущими столбцами таблицы.',
    icon: 'up',
  },
  export: {
    label: 'Экспорт данных в Excel',
    description: 'Позволяет скачать записи таблицы в файле Excel.',
    icon: 'down',
  },
} as const;

type Setting = keyof typeof options;
type Values = Record<Setting, boolean>;
type SettingsProps = { values: Values; onChange: (setting: Setting, enabled: boolean) => void };

const groups: { title: string; settings: Setting[] }[] = [
  { title: 'Фильтр по периоду', settings: ['undated'] },
  { title: 'Действия с таблицей', settings: ['add', 'clear'] },
  { title: 'Работа с Excel', settings: ['import', 'export'] },
];

const variants = [
  { id: 'list', label: 'Список' },
  { id: 'cards', label: 'Карточки' },
  { id: 'matrix', label: 'Матрица' },
  { id: 'sections', label: 'Секции' },
  { id: 'details', label: 'Панель с деталями' },
] as const;

type Variant = (typeof variants)[number]['id'];

const defaults: Values = { undated: true, add: true, clear: true, import: true, export: true };

function selectedVariant(): Variant {
  return variants.find(({ id }) => `#${id}` === window.location.hash)?.id ?? 'list';
}

function OptionIcon({ setting }: { setting: Setting }): JSX.Element {
  const { icon } = options[setting];
  return icon === 'trash' ? <WorkspaceIcon name={icon} /> : <PersonnelBlockIcon name={icon} />;
}

function Toggle({
  setting,
  values,
  onChange,
  checkbox = false,
}: SettingsProps & { setting: Setting; checkbox?: boolean }): JSX.Element {
  return (
    <input
      className={checkbox ? styles.checkbox : styles.toggle}
      type="checkbox"
      role={checkbox ? undefined : 'switch'}
      aria-label={options[setting].label}
      checked={values[setting]}
      onChange={(event) => onChange(setting, event.currentTarget.checked)}
    />
  );
}

function SettingRow(props: SettingsProps & { setting: Setting }): JSX.Element {
  const { setting } = props;
  return (
    <label className={styles.settingRow}>
      <span className={styles.glyph} data-setting={setting}>
        <OptionIcon setting={setting} />
      </span>
      <span className={styles.settingCopy}>
        <strong>{options[setting].label}</strong>
        <span>{options[setting].description}</span>
      </span>
      <Toggle {...props} />
    </label>
  );
}

function SettingsList(props: SettingsProps): JSX.Element {
  return (
    <div className={styles.list}>
      {groups.map(({ title, settings }) => (
        <section key={title} className={styles.listGroup}>
          <h3>{title}</h3>
          {settings.map((setting) => (
            <SettingRow key={setting} setting={setting} {...props} />
          ))}
        </section>
      ))}
    </div>
  );
}

function SettingsCards({ values, onChange }: SettingsProps): JSX.Element {
  return (
    <div className={styles.cardGroups}>
      {groups.map(({ title, settings }) => (
        <section className={styles.cardGroup} key={title}>
          <h3>{title}</h3>
          <div className={styles.cards}>
            {settings.map((setting) => (
              <label className={styles.card} key={setting} data-enabled={values[setting]}>
                <span className={styles.cardTop}>
                  <span className={styles.glyph} data-setting={setting}>
                    <OptionIcon setting={setting} />
                  </span>
                  <Toggle setting={setting} values={values} onChange={onChange} checkbox />
                </span>
                <span className={styles.settingCopy}>
                  <strong>{options[setting].label}</strong>
                  <span>{options[setting].description}</span>
                </span>
              </label>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}

function SettingsMatrix({ values, onChange }: SettingsProps): JSX.Element {
  return (
    <TableSettingsMatrix
      groups={groups.map(({ title, settings }) => ({
        title,
        rows: settings.map((setting) => ({
          label: options[setting].label,
          description: options[setting].description,
          checked: values[setting],
          onChange: (enabled) => onChange(setting, enabled),
        })),
      }))}
    />
  );
}

function SettingsSections(props: SettingsProps): JSX.Element {
  return (
    <div className={styles.accordion}>
      {groups.map(({ title, settings }) => (
        <details key={title} open={settings.includes('add')}>
          <summary>
            <span className={styles.glyph}>
              <OptionIcon setting={settings[0]} />
            </span>
            <strong>{title}</strong>
            <span className={styles.sectionCount}>
              {settings.filter((setting) => props.values[setting]).length} из {settings.length}
            </span>
            <span className={styles.chevron}>
              <WorkspaceIcon name="chevron" />
            </span>
          </summary>
          <div className={styles.sectionBody}>
            {settings.map((setting) => (
              <SettingRow setting={setting} key={setting} {...props} />
            ))}
          </div>
        </details>
      ))}
    </div>
  );
}

function SettingsDetails(props: SettingsProps): JSX.Element {
  const [selected, setSelected] = useState<Setting>('add');
  const { label, description } = options[selected];
  return (
    <div className={styles.details}>
      <div className={styles.detailMenu} role="group" aria-label="Выбор настройки">
        {groups.map(({ title, settings }) => (
          <div className={styles.detailMenuGroup} key={title}>
            <h3>{title}</h3>
            {settings.map((setting) => (
              <button
                className={`btn btn--ghost btn--compact ${styles.detailButton}`}
                type="button"
                key={setting}
                aria-pressed={selected === setting}
                onClick={() => setSelected(setting)}
              >
                <span className={styles.dot} data-enabled={props.values[setting]} />
                {options[setting].label}
              </button>
            ))}
          </div>
        ))}
      </div>
      <div className={styles.detailPanel}>
        <span className={styles.glyph} data-setting={selected}>
          <OptionIcon setting={selected} />
        </span>
        <h3>{label}</h3>
        <p>{description}</p>
        <label className={styles.detailToggle}>
          <span>{props.values[selected] ? 'Включено' : 'Выключено'}</span>
          <Toggle setting={selected} {...props} />
        </label>
      </div>
    </div>
  );
}

const variantPanels = {
  list: SettingsList,
  cards: SettingsCards,
  matrix: SettingsMatrix,
  sections: SettingsSections,
  details: SettingsDetails,
};

const toolbarItems: { setting: Setting; label: string }[] = [
  { setting: 'import', label: 'Импорт из Excel' },
  { setting: 'export', label: 'Экспорт в Excel' },
  { setting: 'clear', label: 'Очистить список' },
  { setting: 'add', label: 'Добавить строку' },
];

const residents = [
  { name: 'Анна Смирнова', date: '04.11.2026' },
  { name: 'Михаил Орлов', date: '11.11.2026' },
  { name: 'Ольга Соколова', date: null },
];

function TablePreview({ values }: { values: Values }): JSX.Element {
  const visibleRows = residents.filter(({ date }) => date || values.undated);
  const actions = toolbarItems.filter(({ setting }) => values[setting]);
  return (
    <aside className={styles.preview} aria-labelledby="preview-title">
      <h2 id="preview-title">Предпросмотр вкладки</h2>
      <section className={styles.sample}>
        <header className={styles.sampleHeader}>
          <h3>Проживающие</h3>
          <span className={styles.rowCount} aria-live="polite">
            {visibleRows.length} из {residents.length} записей
          </span>
        </header>
        <div className={styles.period}>
          <PersonnelBlockIcon name="plans" />
          <span>Период</span>
          <strong>1–30 ноября 2026</strong>
        </div>
        <ul className={styles.sampleActions} aria-label="Видимые кнопки">
          {actions.map(({ setting, label }) => (
            <li key={setting} data-add={setting === 'add'}>
              <OptionIcon setting={setting} />
              {label}
            </li>
          ))}
          {!actions.length && <li className={styles.actionsEmpty}>Кнопки скрыты</li>}
        </ul>
        <table className={styles.sampleTable} aria-label="Пример списка проживающих">
          <thead>
            <tr>
              <th scope="col">ФИО</th>
              <th scope="col">Дата заселения</th>
            </tr>
          </thead>
          <tbody>
            {visibleRows.map(({ name, date }) => (
              <tr key={name}>
                <td>{name}</td>
                <td>{date ?? <span className={styles.undated}>Без даты</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </aside>
  );
}

export function SettingsLab(): JSX.Element {
  const [variant, setVariant] = useState(selectedVariant);
  const [values, setValues] = useState(defaults);
  useEffect(() => {
    const sync = () => setVariant(selectedVariant());
    window.addEventListener('hashchange', sync);
    return () => window.removeEventListener('hashchange', sync);
  }, []);
  const SettingsPanel = variantPanels[variant];
  return (
    <main className={styles.page}>
      <header className={styles.header}>
        <div className={styles.context}>
          <WorkspaceIcon name="house" />
          <span>Общежитие</span>
          <WorkspaceIcon name="chevron" />
          <span>Проживающие</span>
        </div>
        <div className={styles.intro}>
          <div>
            <h1>Варианты настроек вкладки</h1>
            <p>Меняйте настройки и смотрите, как они влияют на таблицу.</p>
          </div>
          <button
            type="button"
            className="btn btn--outline btn--compact"
            disabled={Object.values(values).every(Boolean)}
            onClick={() => setValues(defaults)}
          >
            Сбросить пример
          </button>
        </div>
      </header>
      <nav className={styles.variants} aria-label="Варианты оформления">
        {variants.map(({ id, label }) => (
          <a key={id} href={`#${id}`} aria-current={variant === id ? 'true' : undefined}>
            {label}
          </a>
        ))}
      </nav>
      <div className={styles.workspace}>
        <section className={styles.editor} aria-labelledby="settings-title">
          <h2 id="settings-title">Фильтр и действия</h2>
          <SettingsPanel
            values={values}
            onChange={(setting, enabled) =>
              setValues((current) => ({ ...current, [setting]: enabled }))
            }
          />
        </section>
        <TablePreview values={values} />
      </div>
    </main>
  );
}
