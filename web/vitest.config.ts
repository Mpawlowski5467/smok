import { defineConfig } from 'vitest/config';
import { fileURLToPath, URL } from 'node:url';
// Unit tests live beside the source. Playwright owns ./tests and is run separately.
export default defineConfig({
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  test: { include: ['src/**/*.test.{ts,tsx}'], environment: 'node' },
});
