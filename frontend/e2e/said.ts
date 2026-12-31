import type { Locator } from '@playwright/test';

/** What a screen reader is told of the element: the rolling figures are left out. */
export function said(locator: Locator) {
    return locator.evaluate(element => {
        const copy = element.cloneNode(true) as Element;
        copy.querySelectorAll('[aria-hidden="true"]').forEach(hidden => hidden.remove());
        return copy.textContent!.replace(/\s+/g, ' ').trim();
    });
}
