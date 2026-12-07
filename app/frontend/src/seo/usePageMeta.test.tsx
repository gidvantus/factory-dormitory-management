import { render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { absoluteUrl, applyPageMeta, usePageMeta } from './usePageMeta';
import type { PageMeta } from './meta';

/**
 * Применение метаданных к `document.head`: тег обновляется, а не дублируется, и
 * поля со значением `null` не затирают то, что поставил сам экран.
 */
function Probe({ meta }: { meta: PageMeta }): null {
  usePageMeta(meta);
  return null;
}

const PRICING: PageMeta = {
  title: 'Тарифы и цены — Домовой',
  description: 'Две лицензии — на 6 и на 12 месяцев.',
  canonicalPath: '/pricing',
  robots: 'index, follow',
};

afterEach(() => {
  document.head
    .querySelectorAll('meta[name="description"], meta[name="robots"], link[rel="canonical"]')
    .forEach((element) => element.remove());
  document.title = '';
});

describe('usePageMeta', () => {
  it('ставит title, description, canonical и robots', () => {
    render(<Probe meta={PRICING} />);

    expect(document.title).toBe('Тарифы и цены — Домовой');
    expect(document.head.querySelector('meta[name="description"]')).toHaveAttribute(
      'content',
      'Две лицензии — на 6 и на 12 месяцев.',
    );
    expect(document.head.querySelector('link[rel="canonical"]')).toHaveAttribute(
      'href',
      `${window.location.origin}/pricing`,
    );
    expect(document.head.querySelector('meta[name="robots"]')).toHaveAttribute(
      'content',
      'index, follow',
    );
  });

  it('обновляет существующие теги, а не плодит дубли', () => {
    const { rerender } = render(<Probe meta={PRICING} />);
    rerender(
      <Probe
        meta={{
          title: null,
          description: null,
          canonicalPath: '/cabinet',
          robots: 'noindex, nofollow',
        }}
      />,
    );

    expect(document.head.querySelectorAll('link[rel="canonical"]')).toHaveLength(1);
    expect(document.head.querySelector('link[rel="canonical"]')).toHaveAttribute(
      'href',
      `${window.location.origin}/cabinet`,
    );
    expect(document.head.querySelectorAll('meta[name="robots"]')).toHaveLength(1);
    expect(document.head.querySelector('meta[name="robots"]')).toHaveAttribute(
      'content',
      'noindex, nofollow',
    );
  });

  it('null не перетирает заголовок и описание, которые поставил экран', () => {
    document.title = 'Обзор — Домовой';
    applyPageMeta({
      title: null,
      description: null,
      canonicalPath: '/cabinet',
      robots: 'noindex, nofollow',
    });

    expect(document.title).toBe('Обзор — Домовой');
    expect(document.head.querySelector('meta[name="description"]')).toBeNull();
  });

  it('canonical главной кончается слэшем', () => {
    expect(absoluteUrl('/')).toBe(`${window.location.origin}/`);
  });

  it('canonical не склеивает origin с путём без слэша', () => {
    expect(absoluteUrl('pricing')).toBe(`${window.location.origin}/pricing`);
  });
});

describe('смена маршрута', () => {
  it('повторный рендер с другим адресом переносит canonical', () => {
    const { rerender } = render(<Probe meta={PRICING} />);
    rerender(<Probe meta={{ ...PRICING, canonicalPath: '/', title: 'Главная' }} />);

    expect(document.head.querySelector('link[rel="canonical"]')).toHaveAttribute(
      'href',
      `${window.location.origin}/`,
    );
    expect(document.title).toBe('Главная');
  });
});
