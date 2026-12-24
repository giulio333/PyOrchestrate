// What a browser has to say against a page.
import type { Page } from '@playwright/test';

/** Everything the browser complains about, from now on. */
export function complaints(page: Page): string[] {
    const found: string[] = [];
    page.on('console', message => {
        if (['error', 'warning'].includes(message.type())) found.push(message.text());
    });
    page.on('pageerror', error => found.push(String(error)));
    // Leaving a page aborts what it was still fetching: that is no complaint.
    let left = '';
    // A reading may also date from before a move within the application.
    let leaving = false;
    page.on('request', request => {
        if (!request.isNavigationRequest()) return;
        left = page.url();
        leaving = true;
    });
    page.on('domcontentloaded', () => { leaving = false; });
    page.on('requestfailed', request => {
        const aborted = request.failure()?.errorText === 'net::ERR_ABORTED';
        // The logs are given up with their page, and for those of other filters.
        if (aborted && new URL(request.url()).pathname === '/api/logs') return;
        if (aborted && request.headers()['referer'] === left) return;
        if (aborted && leaving && new URL(request.url()).pathname.startsWith('/api/')) return;
        found.push(`failed ${request.url()}`);
    });
    page.on('response', response => {
        if (response.status() >= 400) found.push(`${response.status()} ${response.url()}`);
    });
    return found;
}
