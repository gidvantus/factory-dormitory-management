import { useState } from 'react';
import type { Demo } from './model';
import { demoManagers, demoStatuses, saveContact, example, loadDemo, storageKey } from './model';
import { type Contact, normal, tileExtras } from '../../crm/cards/model';
import { ContactTile, Icon, WindowFrame } from '../../crm/cards/Shared';
import { Settings } from '../../crm/cards/Settings';
import { CardForm } from '../../crm/cards/CardForm';
import s from '../../crm/cards/Cards.module.css';

type Screen = 'list' | 'settings' | 'external' | 'create' | 'card' | 'reset';
function initialScreen(): Screen {
  const hash = window.location.hash.slice(1);
  return hash === 'settings' || hash === 'external' || hash === 'card' || hash === 'create'
    ? hash
    : 'list';
}

export function CardsLab() {
  const [demo, setDemo] = useState(loadDemo);
  const author = demo.currentManager ?? demoManagers[0];
  const [screen, setScreen] = useState<Screen>(initialScreen);
  const [current, setCurrent] = useState(demo.contacts[0].id);
  const [search, setSearch] = useState('');
  const [message, setMessage] = useState('');
  const person = demo.contacts.find((contact) => contact.id === current)!;
  const filtered = demo.contacts.filter((contact) =>
    Object.values(contact.values).some((value) => normal(value).includes(normal(search))),
  );
  const extras = tileExtras(demo.fields, demo.tileFieldIds);
  function show(next: Screen) {
    setMessage('');
    setScreen(next);
    if (window.location.hash)
      history.replaceState(null, '', window.location.pathname + window.location.search);
  }
  function save(next: Demo) {
    setDemo(next);
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(next));
    } catch {
      setMessage('Сохранено до перезагрузки страницы');
    }
  }
  function saveCard(card: Contact) {
    const exists = screen === 'card';
    if (!exists) setSearch('');
    setCurrent(card.id);
    show('card');
    save({
      ...demo,
      contacts: exists
        ? demo.contacts.map((old) => (old.id === card.id ? card : old))
        : [card, ...demo.contacts],
    });
  }
  function close() {
    show('list');
  }

  return (
    <div className={s.cards}>
      <header className={s.mast}>
        <div className={s.brand}>
          <span className={s.symbol}>
            <Icon name="house" size={24} />
          </span>
          Домовой
        </div>
        <span className={s.demo}>Тестовая страница</span>
        <label className={s.demoManager}>
          Менеджер в примере
          <select
            value={author}
            onChange={(event) => save({ ...demo, currentManager: event.target.value })}
          >
            {demoManagers.map((name) => (
              <option key={name}>{name}</option>
            ))}
          </select>
        </label>
        <button onClick={() => show('reset')} className={s.reset}>
          <Icon name="reset" size={16} />
          Сбросить пример
        </button>
      </header>
      <main className={s.page}>
        <div className={s.heading}>
          <div>
            <p className={s.eyebrow}>Рабочее пространство</p>
            <h1>CRM</h1>
            <p>Карточки контактов и история изменений</p>
          </div>
          <div className={s.actions}>
            <button className="btn btn--ghost btn--compact" onClick={() => show('settings')}>
              <Icon name="settings" />
              Настройки
            </button>
            <button className="btn btn--primary btn--compact" onClick={() => show('create')}>
              <Icon name="plus" />
              Создать карточку
            </button>
          </div>
        </div>
        {message && (
          <div role="status" className={s.notice}>
            <Icon name="check" />
            {message}
          </div>
        )}
        <section className={s.contacts} aria-labelledby="contacts-title">
          <div className={s.toolbar}>
            <h2 id="contacts-title">
              Контакты <span>{filtered.length}</span>
            </h2>
            <label>
              <Icon name="search" />
              <input
                aria-label="Поиск по карточкам"
                type="search"
                placeholder="Поиск по карточкам"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </label>
          </div>
          <div className={s.contactGrid}>
            {filtered.map((contact) => (
              <ContactTile
                key={contact.id}
                person={contact}
                fields={demo.fields}
                extras={extras}
                onOpen={() => {
                  setCurrent(contact.id);
                  show('card');
                }}
              />
            ))}
          </div>
          {!filtered.length && <p className={s.noResults}>Карточки не найдены</p>}
        </section>
        <p className={s.caption}>Данные примера хранятся только в этой вкладке браузера.</p>
      </main>
      {(screen === 'settings' || screen === 'external') && (
        <Settings
          config={demo}
          initialExternal={screen === 'external'}
          onClose={close}
          onSave={(fields, tileFieldIds) => {
            close();
            setMessage('Настройки применены ко всем карточкам');
            save({ ...demo, fields, tileFieldIds });
          }}
        />
      )}
      {(screen === 'create' || screen === 'card') && (
        <CardForm
          key={screen}
          author={author}
          fields={demo.fields}
          statuses={demoStatuses}
          showResponsible={false}
          person={screen === 'card' ? person : undefined}
          onClose={close}
          onSave={({ values, statusId }) => {
            const updated = saveContact(
              demo.fields,
              values,
              author,
              screen === 'card' ? person : undefined,
              statusId,
            );
            saveCard(updated);
            return {
              values: updated.values,
              statusId: updated.statusId ?? null,
              responsibleUserId: updated.responsibleUserId ?? null,
              responsibleName: updated.responsibleName ?? null,
            };
          }}
          onSend={(text) =>
            saveCard({
              ...person,
              history: [
                { action: 'message', author, at: new Date().toISOString(), text },
                ...person.history,
              ],
            })
          }
        />
      )}
      {screen === 'reset' && (
        <WindowFrame title="Сбросить пример?" variant="reset" onClose={close}>
          <p className={s.question}>
            Вернутся исходные поля и пять тестовых контактов. Изменения в этом примере будут
            удалены.
          </p>
          <footer className={s.bottom}>
            <button className="btn btn--ghost btn--compact" onClick={close}>
              Отмена
            </button>
            <button
              className="btn btn--primary btn--compact"
              onClick={() => {
                setCurrent(example.contacts[0].id);
                setSearch('');
                close();
                save(example);
              }}
            >
              Сбросить
            </button>
          </footer>
        </WindowFrame>
      )}
    </div>
  );
}
