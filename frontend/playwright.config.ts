import { defineConfig } from '@playwright/test';

export default defineConfig({
    testDir: 'e2e',
    testMatch: '*.spec.ts',
    // Every test starts an orchestrator and a web server: more would swamp a laptop.
    workers: 4,
    use: {
        // The installed Chrome on a laptop, Playwright's Chromium in CI.
        channel: process.env.CI ? undefined : 'chrome',
        trace: 'retain-on-failure',
    },
});
