/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react';
import { defineConfig, type Plugin } from 'vite';

/**
 * The page is empty until its script runs, which also sets the theme that was chosen:
 * drawn before it, a dark page would start with a white flash.
 */
const scriptFirst: Plugin = {
    name: 'script-first',
    apply: 'build',
    transformIndexHtml: {
        order: 'post',
        handler: html => html.replace('<script type="module"', '$& blocking="render"'),
    },
};

export default defineConfig({
    plugins: [react(), scriptFirst],
    server: {
        proxy: { '/api': 'http://127.0.0.1:8000' },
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
