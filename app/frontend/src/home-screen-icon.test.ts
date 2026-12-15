import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

/**
 * Иконка ярлыка на домашнем экране iPhone. iOS Safari не берёт inline-SVG
 * favicon как иконку ярлыка и рисует заглушку с буквой, поэтому в `public/`
 * лежит непрозрачная RGB PNG 180×180, а `index.html` ссылается на неё через
 * `rel="apple-touch-icon"`. Тест текстовый и читает байты PNG напрямую: иначе
 * альфа-канал или другой размер всплывут только на iPhone.
 */
const SHELL = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8');
const ICON = readFileSync(resolve(process.cwd(), 'public/apple-touch-icon.png'));

const PNG_SIGNATURE = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];

describe('иконка ярлыка на домашнем экране iPhone', () => {
  it('index.html подключает apple-touch-icon ровно одной ссылкой', () => {
    expect(SHELL).toContain('<link rel="apple-touch-icon" href="/apple-touch-icon.png" />');
    expect(SHELL.match(/rel="apple-touch-icon"/g)).toHaveLength(1);
  });

  it('index.html сохраняет существующий inline-SVG favicon', () => {
    expect(SHELL).toContain('<link');
    expect(SHELL).toMatch(/rel="icon"/);
    expect(SHELL).toContain('data:image/svg+xml,');
  });

  it('apple-touch-icon.png — файл с сигнатурой PNG', () => {
    expect([...ICON.subarray(0, 8)]).toEqual(PNG_SIGNATURE);
    expect(ICON.subarray(12, 16).toString('ascii')).toBe('IHDR');
  });

  it('apple-touch-icon.png — ровно 180×180 и RGB без альфа-канала', () => {
    const width = ICON.readUInt32BE(16);
    const height = ICON.readUInt32BE(20);
    const bitDepth = ICON[24];
    const colorType = ICON[25];

    expect(width).toBe(180);
    expect(height).toBe(180);
    expect(bitDepth).toBe(8);
    // color type 2 — truecolor RGB без альфа-канала; type 6 (RGBA) дал бы
    // прозрачные/чёрные углы на iOS.
    expect(colorType).toBe(2);
  });
});
