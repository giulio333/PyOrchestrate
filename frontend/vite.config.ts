/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

export default defineConfig({
    plugins: [react()],
    server: {
        // The manifest page is served by pyorchestrate-web, not by this build.
        proxy: {
            '/api': 'http://127.0.0.1:8000',
            '/manifest': 'http://127.0.0.1:8000',
            '/static': 'http://127.0.0.1:8000',
        },
    },
    build: {
        // Committed, and shipped in the Python package.
        outDir: '../PyOrchestrate/web_interface/app',
        emptyOutDir: true,
        // The CSP of the pages forbids data: URLs.
        assetsInlineLimit: 0,
        sourcemap: false,
    },
    // Vitest only: e2e/ belongs to Playwright.
    test: { include: ['src/**/*.test.ts'], css: true },
});
