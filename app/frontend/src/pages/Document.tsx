import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';

import { api, ApiError } from '../api/client';
import type { Document as PublicDocument } from '../api/client';
import { SiteActions } from '../components/SiteActions';
import { SiteHeader } from '../components/SiteHeader';
import { SiteFooter } from '../components/landing/SiteFooter';
import { siteNav } from '../components/siteNav';
import { useAuthDialog } from '../components/useAuthDialog';
import { applyPageMeta } from '../seo/usePageMeta';

const GENERIC_ERROR = 'Не удалось загрузить документ, попробуйте ещё раз';

/**
 * Меню шапки документа: общий публичный список публичных страниц, тот же, что
 * на главной и на прайсе. Якоря ведут на разделы главной (`/#features`),
 * поэтому `onHome: false`; «Тарифы» входит в этот список наравне с остальными
 * пунктами, а не добавляется отдельным случаем.
 */
const NAV = siteNav({ onHome: false });

/**
 * Текст документа в абзацы.
 *
 * Разделитель — пустая строка; лишние пустые строки в тексте схлопываются, чтобы
 * случайный второй перевод строки не превращался в пустой абзац. Разметки здесь
 * нет и быть не должно: текст показывается как plain text, `dangerouslySetInnerHTML`
 * в проекте не используется.
 */
function paragraphsOf(body: string): string[] {
  return body
    .split(/\n\s*\n/)
    .map((paragraph) => paragraph.trim())
    .filter((paragraph) => paragraph.length > 0);
}

/**
 * Публичная страница документа: `/documents/<код>`.
 *
 * Доступна анонимному посетителю — роут стоит вне `RequireAuth`, как `/pricing`.
 * `SessionProvider` всё равно сходит на `/api/me` и получит 401: для анонима это
 * нормальное состояние, а не ошибка страницы. Текст документа лежит в базе, и
 * правка строки SQL-запросом видна без пересборки фронта.
 *
 * Шапка и подвал — ровно те же, что на главной: с меню разделов и кнопками входа
 * и регистрации. Читатель попадает сюда из подвала лендинга и не должен выглядеть
 * ушедшим с сайта: из шапки он возвращается на главную или открывает форму, не
 * теряя открытый документ.
 */
export function Document(): JSX.Element {
  const { code } = useParams<{ code: string }>();
  const [doc, setDoc] = useState<PublicDocument | null>(null);
  const [status, setStatus] = useState<'loading' | 'ready' | 'missing' | 'error'>('loading');
  const { openLogin, openRegister, dialogElement } = useAuthDialog();

  useEffect(() => {
    const controller = new AbortController();
    setStatus('loading');
    setDoc(null);

    if (!code) {
      setStatus('missing');
      return () => controller.abort();
    }

    void api
      .document(code, controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        setDoc(value);
        setStatus('ready');
      })
      .catch((caught: unknown) => {
        if (controller.signal.aborted) return;
        setStatus(caught instanceof ApiError && caught.status === 404 ? 'missing' : 'error');
      });

    return () => controller.abort();
  }, [code]);

  useEffect(() => {
    const previousTitle = window.document.title;
    // Несуществующий документ — soft-404: экран «Документ не найден», но сервер
    // отдаёт его со статусом 200 и `X-Robots-Tag: all` для любого `/documents/*`.
    // Такую страницу индексировать нельзя, canonical уводим на главную.
    if (status === 'missing') {
      applyPageMeta({
        title: 'Документ не найден — Домовой',
        description: null,
        canonicalPath: '/',
        robots: 'noindex, nofollow',
      });
      return () => {
        window.document.title = previousTitle;
      };
    }

    if (!doc) return undefined;
    // Заголовок и описание документа приходят данными, поэтому их ставит сама
    // страница, а не статическая карта маршрутов. canonical — текущий адрес:
    // юридические документы индексируются.
    applyPageMeta({
      title: `${doc.title} — Домовой`,
      description: `${doc.title} — документ сервиса «Домовой».`,
      canonicalPath: `/documents/${doc.code}`,
      robots: 'index, follow',
    });
    return () => {
      window.document.title = previousTitle;
    };
  }, [doc, status]);

  return (
    <div className="app" data-testid="document-page">
      <a className="skip-link" href="#main">
        К основному содержанию
      </a>

      <SiteHeader
        nav={NAV}
        actions={<SiteActions onLogin={openLogin} onRegister={openRegister} />}
      />

      <main className="container document" id="main">
        {status === 'loading' && (
          <p className="document__note" role="status" data-testid="document-loading">
            Загружаем документ…
          </p>
        )}

        {status === 'missing' && (
          <div className="document__note" data-testid="document-missing">
            <h1>Документ не найден</h1>
            <p>Такого документа у Домового нет. Вернитесь на главную и начните оттуда.</p>
            <p>
              <Link className="btn btn--primary" to="/" data-testid="document-home">
                На главную
              </Link>
            </p>
          </div>
        )}

        {status === 'error' && (
          <div className="document__note" role="alert" data-testid="document-error">
            <h1>Документ не открылся</h1>
            <p>{GENERIC_ERROR}</p>
          </div>
        )}

        {status === 'ready' && doc && (
          <article className="document__body">
            <h1 data-testid="document-title">{doc.title}</h1>
            {paragraphsOf(doc.body).map((paragraph, index) => (
              <p key={index} data-testid="document-paragraph">
                {paragraph}
              </p>
            ))}
          </article>
        )}
      </main>

      <SiteFooter />

      {dialogElement}
    </div>
  );
}
