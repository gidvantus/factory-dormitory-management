import { useEffect, useRef, useState } from 'react';
import { type Entry, displayValue } from './model';
import { Icon } from './Shared';
import s from './Cards.module.css';

const dateFormat = new Intl.DateTimeFormat('ru-RU', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});
const timeFormat = new Intl.DateTimeFormat('ru-RU', {
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
});

function Action({ entry }: { entry: Entry }) {
  if (entry.action === 'message') return <>{entry.text}</>;
  if (entry.action === 'created') {
    return (
      <span className={s.created}>
        <Icon name="plus" size={13} />
        Карточка создана
      </span>
    );
  }
  if (entry.action === 'archived') return <>Карточка перенесена в архив</>;
  if (entry.action === 'restored') return <>Карточка восстановлена</>;
  const { before, after, field } = entry;
  const oldText = before ? displayValue(field, before) : 'Не заполнено';
  const newText = after ? displayValue(field, after) : 'Поле очищено';
  return (
    <div className={s.action} title={field.title + ' · ' + oldText + ' → ' + newText}>
      <strong>{field.title}</strong>
      <span className={s.oldValue}>{oldText}</span>
      <span className={s.arrow}>
        <Icon name="forward" size={13} />
        <span className={s.srOnly}>изменено на</span>
      </span>
      <span className={s.newValue} data-cleared={!after}>
        {newText}
      </span>
    </div>
  );
}

type ChatProps = {
  author: string;
  onSend?: (text: string) => Promise<boolean> | void;
  busy?: boolean;
};

function Composer({ author, onSend, busy }: ChatProps) {
  const [draft, setDraft] = useState('');
  const composer = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const text = draft.trim();

  async function send() {
    if (!text || busy || !onSend) return;
    if ((await onSend(text)) === false) return;
    setDraft('');
    requestAnimationFrame(() => {
      // Пока отправляли сообщение, менеджер мог перейти к правке другого поля.
      if (
        document.activeElement !== document.body &&
        !composer.current?.contains(document.activeElement)
      )
        return;
      input.current?.focus({ preventScroll: true });
      composer.current?.scrollIntoView?.({ block: 'nearest' });
    });
  }

  return (
    <div ref={composer} className={s.composer} role="group" aria-label="Чат карточки">
      <div className={s.messageBox}>
        <textarea
          ref={input}
          aria-label="Сообщение"
          placeholder="Напишите сообщение…"
          rows={2}
          value={draft}
          maxLength={10000}
          disabled={busy}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              if (!event.repeat) send();
            }
          }}
        />
        <div className={s.messageTools}>
          <span>{author}</span>
          <button
            type="button"
            className="btn btn--primary btn--compact"
            disabled={!text || busy}
            onClick={send}
          >
            <Icon name="send" size={16} /> Отправить
          </button>
        </div>
      </div>
    </div>
  );
}

export function History({
  entries,
  author,
  onSend,
  busy,
  notice,
}: ChatProps & { entries: Entry[]; notice?: React.ReactNode }) {
  const scroller = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (scroller.current) {
      scroller.current.scrollTop = 0;
      scroller.current.scrollLeft = 0;
    }
  }, [entries]);
  return (
    <section className={s.info} aria-labelledby="history-title">
      <h3 id="history-title">
        <Icon name="history" size={17} />
        История изменений
      </h3>
      {notice ??
        (entries.length === 0 ? (
          <p className={s.blankHistory}>Здесь появятся сообщения и изменения карточки.</p>
        ) : (
          <div ref={scroller} className={s.historyScroll}>
            <table className={s.historyTable} aria-label="История изменений">
              <thead>
                <tr>
                  <th scope="col">Менеджер</th>
                  <th scope="col">Дата</th>
                  <th scope="col">Время</th>
                  <th scope="col">Действие</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((entry, index) => {
                  const stamp = new Date(entry.at);
                  return (
                    <tr
                      className={entry.action === 'message' ? s.messageRow : undefined}
                      key={entries.length - index}
                    >
                      <td>{entry.author || 'Не указан'}</td>
                      <td>
                        <time dateTime={entry.at}>{dateFormat.format(stamp)}</time>
                      </td>
                      <td>
                        <time dateTime={entry.at}>{timeFormat.format(stamp)}</time>
                      </td>
                      <td>
                        <Action entry={entry} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ))}
      {onSend && <Composer author={author} onSend={onSend} busy={busy} />}
    </section>
  );
}
