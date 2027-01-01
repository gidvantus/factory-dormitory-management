import { Link } from 'react-router-dom';
import { useEffect, useRef, type ReactNode } from 'react';
import { type Contact, type Field, contactName, displayValue } from './model';
import s from './Cards.module.css';

const paths = {
  grid: 'M3 4h7v6H3ZM14 4h7v6h-7ZM3 14h7v6H3ZM14 14h7v6h-7Z',
  house: 'M2 11 12 2l10 9M5 9v12h14V9M10 21v-7h4v7',
  settings: 'M3 6h4m4 0h10M3 12h10m4 0h4M3 18h5m4 0h9M7 4v4h4V4ZM13 10v4h4v-4ZM8 16v4h4v-4Z',
  plus: 'M5 12h14M12 5v14',
  close: 'M6 6l12 12M6 18 18 6',
  arrow: 'm9 6 6 6-6 6',
  swap: 'M3 8h17l-4-4M21 16H4l4 4',
  lock: 'M6 10h12v10H6ZM9 10V7a3 3 0 0 1 6 0v3M12 14v2',
  card: 'M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM5 16q3-5 6 0M10 10a2 2 0 1 1-4 0 2 2 0 1 1 4 0ZM15 9h4m-4 5h3',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Zm-2 5 6 6',
  edit: 'M4 16 17 3l4 4L8 20l-5 1ZM14 6l4 4',
  reset: 'M4 10a8 8 0 1 1 1 7M4 4v6h6',
  check: 'm5 12 4 4L19 6',
  eye: 'M2 12q10-16 20 0-10 16-20 0ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z',
  forward: 'M4 12h16m-6-6 6 6-6 6',
  history: 'M3 5v5h5m-5 0a9 9 0 1 1 1 7M12 7v5l4 2',
  send: 'M21 3 3 10l7 3 3 8ZM10 13 21 3',
  text: 'M4 7V4h16v3M12 4v16M8 20h8',
  number: 'M9 3 6 21M18 3l-3 18M4 9h17M3 15h17',
  date: 'M4 5h16v16H4ZM8 3v4m8-4v4M4 10h16M8 14h2m4 0h2m-8 3h2',
  select: 'M3 5h18v14H3Zm5 5 4 4 4-4',
  checkbox: 'M3 3h18v18H3Zm4 9 3 3 7-7',
  textarea: 'M4 5h16M4 10h16M4 15h16M4 20h9',
  tel: 'M3 4l5-1 3 6-3 2q2 4 5 5l2-3 6 3-1 5Q4 21 3 4Z',
  email: 'M3 5h18v14H3Zm0 1 9 7 9-7',
};

export function Icon({ name, size = 18 }: { name: keyof typeof paths; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={paths[name]} />
    </svg>
  );
}

export function WindowFrame({
  title,
  onClose,
  children,
  actions,
  variant,
  busy = false,
  testId,
}: {
  busy?: boolean;
  testId?: string;
  title: string;
  onClose: () => void;
  children: ReactNode;
  actions?: ReactNode;
  variant: 'settings' | 'form' | 'detail' | 'reset';
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    if (dialog.showModal) dialog.showModal();
    else {
      dialog.open = true;
      dialog.querySelector('button')?.focus({ preventScroll: true });
    }
    if (variant === 'form') dialog.querySelector('input')?.focus({ preventScroll: true });
    const frame = requestAnimationFrame(() => {
      if (!dialog.contains(document.activeElement))
        dialog.querySelector('button')?.focus({ preventScroll: true });
    });
    return () => {
      cancelAnimationFrame(frame);
      dialog.close?.();
    };
  }, [variant]);
  return (
    <dialog
      ref={ref}
      className={s.window}
      data-testid={testId}
      aria-busy={busy}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          if (!busy) onClose();
        }
      }}
      data-variant={variant}
      aria-labelledby="window-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <header className={s.top}>
        <div className={s.title}>
          <span className={s.symbol}>
            <Icon
              name={variant === 'settings' ? 'settings' : variant === 'reset' ? 'reset' : 'card'}
              size={22}
            />
          </span>
          <h2
            id="window-title"
            data-testid={testId && variant === 'detail' ? 'crm-card-name' : undefined}
          >
            {title}
          </h2>
        </div>
        {actions}
        <button
          type="button"
          className={s.close}
          aria-label="Закрыть"
          disabled={busy}
          data-testid={testId && testId + '-close'}
          onClick={onClose}
        >
          <Icon name="close" />
        </button>
      </header>
      {children}
    </dialog>
  );
}

export function Avatar({ person }: { person: Contact }) {
  return (
    <span className={s.avatar} aria-hidden="true">
      {contactName(person)
        .trim()
        .split(/\s+/)
        .slice(0, 2)
        .map((word) => word[0])
        .join('')
        .toUpperCase()}
    </span>
  );
}

export function ContactTile({
  person,
  fields,
  extras,
  onOpen,
  to,
  active,
  archived,
}: {
  to?: string;
  active?: boolean;
  archived?: boolean;
  person: Contact;
  fields: Field[];
  extras: Field[];
  onOpen?: () => void;
}) {
  const descriptionId = onOpen ? 'contact-details-' + person.id : undefined;
  const content = (
    <>
      <Avatar person={person} />
      <strong title={fields.find((field) => field.id === 'name')?.title}>
        {contactName(person)}
      </strong>
      <Icon name="arrow" size={16} />
      <span className={s.contactDetails} id={descriptionId}>
        {extras.map((field) => {
          const label = field.title.trim() || 'Новое поле';
          return (
            <span className={s.contactLine} key={field.id} title={label}>
              <Icon name={field.format} size={14} />
              <span>
                {field.id !== 'phone' && field.id !== 'email' && (
                  <span className={s.tileLabel}>{label} </span>
                )}
                {displayValue(field, person.values[field.id])}
              </span>
            </span>
          );
        })}
        <span className={s.tag} data-stage={person.statusName || ''} title="Статус">
          {person.statusName || 'Без статуса'}
        </span>
      </span>
    </>
  );
  if (to)
    return (
      <Link
        to={to}
        className={s.contact}
        data-testid={'crm-card-' + person.id}
        data-archived={archived || undefined}
        aria-current={active || undefined}
      >
        {content}
      </Link>
    );
  return onOpen ? (
    <button
      type="button"
      className={s.contact}
      aria-label={'Открыть ' + contactName(person)}
      aria-describedby={descriptionId}
      onClick={onOpen}
    >
      {content}
    </button>
  ) : (
    <div className={s.contact}>{content}</div>
  );
}

export function CardData({
  person,
  fields,
  selected,
}: {
  person: Contact;
  fields: Field[];
  selected?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (selected) ref.current?.scrollIntoView?.({ block: 'nearest' });
  }, [selected]);
  return (
    <section className={s.sheet} aria-label="Данные карточки">
      <div ref={selected === 'name' ? ref : undefined} data-active={selected === 'name'}>
        {selected === 'name' && (
          <div className={s.nameLabel}>
            {fields.find((f) => f.id === selected)?.title || 'Новое поле'}
          </div>
        )}
        <div className={s.profile}>
          <Avatar person={person} />
          <strong>{contactName(person)}</strong>
        </div>
      </div>
      <dl>
        <div ref={selected === 'status' ? ref : undefined} data-active={selected === 'status'}>
          <dt>Статус</dt>
          <dd>
            <span className={s.tag} data-stage={person.statusName || ''}>
              {person.statusName || 'Без статуса'}
            </span>
          </dd>
        </div>
        {fields
          .filter((field) => field.id !== 'name')
          .map((field) => {
            const raw = person.values[field.id];
            return (
              <div
                key={field.id}
                ref={selected === field.id ? ref : undefined}
                data-active={selected === field.id}
              >
                <dt>{field.title.trim() || 'Новое поле'}</dt>
                <dd>
                  {!raw ? (
                    <span className={s.emptyValue}>Не заполнено</span>
                  ) : field.format === 'select' ? (
                    <span className={s.tag}>{raw}</span>
                  ) : (
                    displayValue(field, raw)
                  )}
                </dd>
              </div>
            );
          })}
      </dl>
    </section>
  );
}
