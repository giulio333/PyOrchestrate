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
    page.on('request', request => {
        if (request.isNavigationRequest()) left = page.url();
    });
    page.on('requestfailed', request => {
        const aborted = request.failure()?.errorText === 'net::ERR_ABORTED';
        // The console gives up a reading for a newer one, as when a page needs more of it.
        if (aborted && new URL(request.url()).pathname.startsWith('/api/')) return;
        if (aborted && request.headers()['referer'] === left) return;
        found.push(`failed ${request.url()}`);
    });
    page.on('response', response => {
        if (response.status() >= 400) found.push(`${response.status()} ${response.url()}`);
    });
    return found;
}
