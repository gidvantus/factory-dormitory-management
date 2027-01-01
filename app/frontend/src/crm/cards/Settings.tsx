import { useRef, useState } from 'react';
import {
  type Field,
  type CardLayout,
  type Contact,
  formats,
  isCore,
  normal,
  fieldError,
  fixedOnTile,
  maxTileExtras,
  tileExtras,
} from './model';
import { CardData, ContactTile, Icon, WindowFrame } from './Shared';
import s from './Cards.module.css';

type Props = {
  config: CardLayout;
  busy?: boolean;
  saveError?: string;
  onClose: () => void;
  onSave: (fields: Field[], tileFieldIds: string[]) => void;
  initialExternal?: boolean;
};

export function Settings({
  config,
  busy,
  saveError,
  onClose,
  onSave,
  initialExternal = false,
}: Props) {
  const [external, setExternal] = useState(initialExternal);
  const [tileIds, setTileIds] = useState(() =>
    tileExtras(config.fields, config.tileFieldIds).map((field) => field.id),
  );
  const [fields, setFields] = useState(config.fields);
  const [selected, setSelected] = useState('name');
  const [reverse, setReverse] = useState(false);
  const [showBase, setShowBase] = useState(false);
  const [pending, setPending] = useState<Record<string, string>>({});
  const [error, setError] = useState('');
  const [mobilePreview, setMobilePreview] = useState(false);
  const editor = useRef<HTMLDivElement>(null);
  const previews: Contact[] = config.contacts.length
    ? config.contacts
    : [
        {
          id: 'preview',
          values: {
            name: 'Имя контакта',
            phone: '+7 (900) 000-00-00',
            email: 'contact@example.org',
          },
          history: [],
          statusId: null,
          statusName: null,
        },
      ];
  const person = previews[0];
  const extras = tileExtras(fields, tileIds);
  const full = extras.length >= maxTileExtras;

  function switchTab(outside: boolean) {
    setExternal(outside);
    setMobilePreview(false);
  }

  const custom = fields.filter((field) => !isCore(field));

  function change(field: Field) {
    setFields(fields.map((row) => (row.id === field.id ? field : row)));
    setError('');
  }

  function expand(field: Field, focus = false) {
    setSelected(field.id);
    setError('');
    if (isCore(field)) setShowBase(true);
    requestAnimationFrame(() => {
      if (focus) editor.current?.querySelector('input')?.focus({ preventScroll: true });
      editor.current?.scrollIntoView?.({ block: 'nearest' });
    });
  }

  function newField() {
    const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
      byte.toString(16).padStart(2, '0'),
    ).join('');
    const field: Field = { id, title: '', format: 'text' };
    setFields([...fields, field]);
    expand(field, true);
  }

  function removeDraft(id: string) {
    setFields(fields.filter((field) => field.id !== id));
    setTileIds(tileIds.filter((key) => key !== id));
    setSelected('');
    setError('');
  }

  function addOption(field: Field) {
    const value = pending[field.id]?.trim();
    if (!value) return;
    if (field.options?.some((option) => normal(option) === normal(value))) {
      setError('Такой вариант уже есть');
      return;
    }
    change({ ...field, options: [...(field.options ?? []), value] });
    setPending({ ...pending, [field.id]: '' });
  }

  function save() {
    const result: Field[] = [];
    for (const field of fields) {
      const value = field.format === 'select' && pending[field.id]?.trim();
      const next = { ...field, title: field.title.trim() };
      if (value) {
        if (field.options?.some((option) => normal(option) === normal(value))) {
          switchTab(false);
          expand(field);
          setError('Такой вариант уже есть');
          return;
        }
        next.options = [...(field.options ?? []), value];
      }
      if (next.format !== 'select') delete next.options;
      // При совпадении названий исправлять нужно добавленное или переименованное поле.
      const original = config.fields.find((saved) => saved.id === field.id);
      const message = original?.title === next.title ? '' : fieldError(next, fields);
      if (message) {
        switchTab(false);
        expand(field, true);
        setError(message);
        return;
      }
      result.push(next);
    }
    onSave(
      result,
      extras.map((field) => field.id),
    );
  }

  function choice(field: Field) {
    const fixed = fixedOnTile(field);
    const checked = fixed || tileIds.includes(field.id);
    const title = field.title.trim() || 'Новое поле';
    return (
      <label key={field.id} className={s.choice}>
        <input
          type="checkbox"
          aria-label={title}
          disabled={fixed || (full && !checked)}
          checked={checked}
          onChange={() =>
            setTileIds(checked ? tileIds.filter((id) => id !== field.id) : [...tileIds, field.id])
          }
        />
        <strong>{title}</strong>
        <span>
          <Icon name={fixed ? 'lock' : field.format} size={15} />
          {fixed ? 'Обязательно' : formats[field.format]}
        </span>
      </label>
    );
  }

  function row(field: Field) {
    const active = field.id === selected;
    const saved = config.fields.find((item) => item.id === field.id);
    const title = field.title.trim() || 'Новое поле';
    const options = field.options ?? [];
    return (
      <div key={field.id} className={s.fieldRow} data-active={active}>
        <button
          className={s.rowButton}
          type="button"
          aria-expanded={active}
          onClick={() => (active ? setSelected('') : expand(field))}
        >
          <span className={s.formatIcon}>
            <Icon name={field.format} />
          </span>
          <strong>{title}</strong>
          <span>{formats[field.format]}</span>
          <Icon name={active ? 'close' : 'edit'} size={15} />
        </button>
        {active && (
          <div className={s.editor} ref={editor}>
            <div className={s.pair}>
              <label>
                Название поля
                <input
                  value={field.title}
                  maxLength={70}
                  placeholder="Например, Город"
                  onChange={(event) => change({ ...field, title: event.target.value })}
                />
              </label>
              {saved ? (
                <div>
                  Формат
                  <div className={s.locked} title="После сохранения формат изменить нельзя">
                    <Icon name="lock" size={16} />
                    {formats[field.format]}
                  </div>
                </div>
              ) : (
                <label>
                  Формат
                  <select
                    value={field.format}
                    onChange={(event) => {
                      change({ ...field, format: event.target.value as Field['format'] });
                      expand(field);
                    }}
                  >
                    {Object.entries(formats).map(([key, title]) => (
                      <option key={key} value={key}>
                        {title}
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </div>
            {field.format === 'select' && (
              <div className={s.options}>
                <span>Варианты ответа</span>
                {!!options.length && (
                  <div className={s.chips}>
                    {options.map((option) => (
                      <span key={option}>
                        {option}
                        {!saved?.options?.includes(option) && (
                          <button
                            aria-label={'Убрать вариант ' + option}
                            onClick={() =>
                              change({
                                ...field,
                                options: options.filter((item) => item !== option),
                              })
                            }
                          >
                            <Icon name="close" size={14} />
                          </button>
                        )}
                      </span>
                    ))}
                  </div>
                )}
                <div className={s.addOption}>
                  <input
                    aria-label="Новый вариант"
                    placeholder="Новый вариант"
                    value={pending[field.id] ?? ''}
                    maxLength={80}
                    onChange={(event) => {
                      setPending({ ...pending, [field.id]: event.target.value });
                      setError('');
                    }}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') {
                        event.preventDefault();
                        addOption(field);
                      }
                    }}
                  />
                  <button
                    type="button"
                    disabled={!pending[field.id]?.trim()}
                    className="btn btn--ghost btn--compact"
                    onClick={() => addOption(field)}
                  >
                    <Icon name="plus" size={16} />
                    Добавить
                  </button>
                </div>
              </div>
            )}
            {error && (
              <div role="alert" className={s.error}>
                {error}
              </div>
            )}
            {!saved && (
              <button type="button" className={s.discard} onClick={() => removeDraft(field.id)}>
                Убрать новое поле
              </button>
            )}
          </div>
        )}
      </div>
    );
  }

  return (
    <WindowFrame
      title="Настройки CRM"
      variant="settings"
      busy={busy}
      onClose={onClose}
      actions={
        <button
          className={s.swap}
          title="Поменять панели местами"
          aria-label="Поменять панели местами"
          aria-pressed={reverse}
          onClick={() => setReverse(!reverse)}
        >
          <Icon name="swap" size={20} />
        </button>
      }
    >
      <div className={s.columns} data-reverse={reverse} data-preview={mobilePreview}>
        <nav className={s.nav} aria-label="Разделы настроек">
          <p className={s.eyebrow}>Разделы</p>
          <button aria-pressed={!mobilePreview} onClick={() => setMobilePreview(false)}>
            <Icon name="card" size={20} />
            Настройка карточек
          </button>
          <button
            className={s.mobileOnly}
            aria-pressed={mobilePreview}
            onClick={() => setMobilePreview(true)}
          >
            <Icon name="eye" />
            Предпросмотр
          </button>
          <div className={s.help}>
            {external ? (
              <>
                <Icon name="grid" size={19} />
                <strong>Список контактов</strong>
                <p>Скрытые здесь поля останутся в открытой карточке. Данные в них сохранятся.</p>
              </>
            ) : (
              <>
                <Icon name="lock" size={19} />
                <strong>Формат поля</strong>
                <p>
                  Выбирается при создании. Затем можно изменить название и дополнить варианты
                  списка.
                </p>
              </>
            )}
          </div>
        </nav>
        <section className={s.middle} aria-label="Настройка карточек">
          <div className={s.settingsTabs} role="tablist" aria-label="Вид настройки">
            {[false, true].map((outside) => (
              <button
                key={String(outside)}
                type="button"
                role="tab"
                id={outside ? 'external-tab' : 'internal-tab'}
                aria-controls="card-settings-panel"
                aria-selected={external === outside}
                tabIndex={external === outside ? 0 : -1}
                onClick={() => switchTab(outside)}
                onKeyDown={(event) => {
                  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
                  event.preventDefault();
                  const next = event.key === 'Home' ? false : event.key === 'End' ? true : !outside;
                  switchTab(next);
                  const tabs =
                    event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>(
                      '[role="tab"]',
                    );
                  tabs?.item(next ? 1 : 0)?.focus();
                }}
              >
                <Icon name={outside ? 'grid' : 'card'} size={17} />
                {outside ? 'Внешняя' : 'Внутренняя'}
              </button>
            ))}
          </div>
          <div
            key={external ? 'external' : 'internal'}
            className={s.tabPanel}
            id="card-settings-panel"
            role="tabpanel"
            aria-labelledby={external ? 'external-tab' : 'internal-tab'}
          >
            {external ? (
              <>
                <div className={s.sticky}>
                  <h3>Карточка в списке контактов</h3>
                  <p>ФИО и статус видны всегда. Выберите до двух дополнительных полей.</p>
                </div>
                <div className={s.choices}>{fields.filter(fixedOnTile).map(choice)}</div>
                <div className={s.groupTitle}>
                  Дополнительные поля{' '}
                  <span role="status">
                    {extras.length} из {maxTileExtras}
                  </span>
                </div>
                <div className={s.choices}>
                  {fields.filter((field) => !fixedOnTile(field)).map(choice)}
                </div>
                {full && (
                  <p className={s.limitHint}>Чтобы выбрать другое поле, снимите одну из галочек.</p>
                )}
              </>
            ) : (
              <>
                <div className={s.sticky}>
                  <div className={s.line}>
                    <h3>Поля карточки</h3>
                    <button
                      className="btn btn--ghost btn--compact"
                      type="button"
                      onClick={newField}
                    >
                      <Icon name="plus" size={17} />
                      Добавить поле
                    </button>
                  </div>
                  <p>Новые поля появятся и в уже созданных карточках.</p>
                </div>
                <button
                  className={s.base}
                  aria-expanded={showBase}
                  onClick={() => setShowBase(!showBase)}
                >
                  <div>
                    <strong>Основные поля</strong>
                    <small>
                      {fields
                        .filter(isCore)
                        .map((f) => f.title)
                        .join(', ')}
                    </small>
                  </div>
                  <Icon name="arrow" size={17} />
                </button>
                {showBase && <div className={s.fieldList}>{fields.filter(isCore).map(row)}</div>}
                <p className={s.groupTitle}>
                  Дополнительные поля <span>{custom.length}</span>
                </p>
                <div className={s.fieldList}>{custom.map(row)}</div>
              </>
            )}
          </div>
        </section>
        <section
          key={external ? 'tiles' : 'details'}
          className={s.preview}
          aria-label="Предпросмотр"
        >
          <div className={s.line}>
            <h3>Предпросмотр</h3>
          </div>
          {external ? (
            <div className={s.tilePreview}>
              {previews.slice(0, 3).map((contact) => (
                <ContactTile key={contact.id} person={contact} fields={fields} extras={extras} />
              ))}
            </div>
          ) : (
            <CardData person={person} fields={fields} selected={selected} />
          )}
        </section>
      </div>
      {saveError && (
        <p role="alert" className={s.alert}>
          {saveError}
        </p>
      )}
      <footer className={s.bottom}>
        <span className={s.note}>
          <Icon name="card" size={19} />
          Настройки применятся ко всем карточкам
        </span>
        <button className="btn btn--ghost btn--compact" disabled={busy} onClick={onClose}>
          Отмена
        </button>
        <button className="btn btn--primary btn--compact" disabled={busy} onClick={save}>
          {busy ? 'Сохраняем…' : 'Сохранить настройки'}
        </button>
      </footer>
    </WindowFrame>
  );
}
