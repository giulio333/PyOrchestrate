import { defineConfig } from '@playwright/test';

export default defineConfig({
    testDir: 'e2e',
    testMatch: '*.spec.ts',
    // A forgotten test.only must not hide the others.
    forbidOnly: Boolean(process.env.CI),
    // Every test starts an orchestrator and a web server: more would swamp a laptop.
    workers: 4,
    use: {
        // The installed Chrome on a laptop, Playwright's Chromium in CI.
        channel: process.env.CI ? undefined : 'chrome',
        // It records every test, and the workflow keeps no trace.
        trace: process.env.CI ? 'off' : 'retain-on-failure',
    },
});
