import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  plugins: [react()],
  server: {
    host: '0.0.0.0',
    port: 5173,
    // В dev-режиме фронт тоже ходит на относительный /api — иначе cookie станет
    // third-party и браузер её отбросит.
    proxy: {
      '/api': {
        target: process.env.VITE_API_PROXY_TARGET ?? 'http://localhost:8001',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
  test: {
    environment: 'jsdom',
    globals: false,
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    // jsdom-файлы тяжёлые, а на общем CPU параллельный прогон упирается в
    // пятисекундный лимит одного теста (это не медленный тест, а конкуренция
    // за процессор). Файлы идут последовательно: прогон длиннее, зато
    // результат детерминирован и таймаут не приходится поднимать.
    fileParallelism: false,
    // `--coverage` без блока давал бы 0 % и падал на отсутствии провайдера.
    // `reportOnFailure` обязателен: иначе красный прогон не оставляет отчёта.
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json-summary'],
      reportOnFailure: true,
      include: ['src/**/*.{ts,tsx}'],
      exclude: [
        'src/**/*.test.{ts,tsx}',
        'src/test/**',
        'src/**/*.d.ts',
        'src/main.tsx',
        'src/pages/*-preview/**',
        'src/pages/*DesignPreview.tsx',
        'src/pages/dormitory-controls-lab/**',
      ],
    },
  },
});
