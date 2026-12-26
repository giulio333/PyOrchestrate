// What the page makes of an answer that is not the one it hoped for.
import { ApiError } from '../../api/client';

const LATER = 'The page shows the actual state as soon as it answers.';

const isNetwork = (error: unknown) =>
    error instanceof ApiError && error.kind === 'offline' && error.status === 0;

export function reasonOf(error: unknown): string {
    if (isNetwork(error)) return 'The web server does not answer';
    // The position among the edits sent says nothing to who made one.
    return (error as Error).message.replace(/^edits\[\d+\]: /, '');
}

/** Only these are about what was sent. After any other failure it can be sent again. */
export const isWrong = (error: unknown) =>
    error instanceof ApiError && (error.status === 400 || error.status === 422);

export function whyStopped(error: unknown, what: 'preview' | 'apply'): string {
    const reason = reasonOf(error);
    if (error instanceof ApiError && error.status === 409) {
        if (reason.startsWith('the generation is')) {
            return `Something else changed the orchestrator (${reason}). Preview again.`;
        }
        // Which one it is now says nothing to who is looking at the page.
        if (reason.startsWith('the orchestrator was started again')) {
            return 'The orchestrator was started again. Preview again.';
        }
        const [, names] = /^these Jobs were .*meanwhile: (.*); try again$/s.exec(reason) ?? [];
        if (names) {
            return 'Something else created, changed or removed Jobs of your draft '
                + `(${names}). Preview again.`;
        }
    }
    if (what === 'preview') return reason;
    if (isNetwork(error)) return `${reason}: the changes may have been applied. ${LATER}`;
    return error instanceof ApiError && error.status === 504 ? `${reason}. ${LATER}` : reason;
}
