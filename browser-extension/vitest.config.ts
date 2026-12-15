import { defineConfig } from 'vitest/config'

// Kept apart from vite.config.ts so tests don't load the web extension build plugins.
export default defineConfig({
  test: {
    include: ['tests/**/*.test.ts'],
    environment: 'node',
  },
})
