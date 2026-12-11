/**
 * Блокировка прокрутки страницы с общим счётчиком.
 *
 * Диалоги открываются вложенно: страница персонала уже держит прокрутку, а
 * поверх неё открывается карточка сотрудника. Если каждый владелец запоминает
 * `overflow` сам, порядок cleanup случаен — и страница остаётся без прокрутки
 * после закрытия верхнего окна. Поэтому владелец один: счётчик, а значение
 * восстанавливается, когда отпустил последний.
 */
let locks = 0;
let previous = '';

export function lockBodyScroll(): () => void {
  if (locks === 0) {
    previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
  }
  locks += 1;
  let released = false;
  return () => {
    if (released) return;
    released = true;
    locks -= 1;
    if (locks === 0) document.body.style.overflow = previous;
  };
}

/** Сброс счётчика между тестами: jsdom живёт дольше одного рендера. */
export function resetBodyScrollLock(): void {
  locks = 0;
  previous = '';
  document.body.style.overflow = '';
}
