// Read the calls to the Services, adding to those already held.
import { request } from './client';
import { CALL, EVERY_EVENT, type HistoryAnswer, toEvent } from './state';
import type { HistoryEvent } from './types';

export interface CallsState {
    /** The oldest first. The same array until something is new. */
    events: HistoryEvent[];
    instance: string;
}

/** Join an answer to what was held, without what the orchestrator has forgotten. */
export function joinedCalls(previous: CallsState | null, answer: HistoryAnswer): CallsState {
    const { instance, capacity_info: { stores }, events: found } = answer;
    const held = previous?.events ?? [];
    const oldest = stores[CALL]?.oldest_seq ?? 0;
    const gone = held.filter(({ seq }) => seq < oldest).length;
    const events = gone || found.length ? [...held.slice(gone), ...found.map(toEvent)] : held;
    return { events, instance };
}

/** Read what came after `previous`, or all there is without it. */
export async function readCalls(
    previous: CallsState | null, signal?: AbortSignal,
): Promise<CallsState> {
    const after = previous?.events.at(-1)?.seq;
    const answer = await request<HistoryAnswer>(
        `/api/history?last=${EVERY_EVENT}&event_type=${CALL}${after ? `&after_seq=${after}` : ''}`,
        undefined, signal);
    // Another orchestrator counts from the start.
    return previous && answer.instance !== previous.instance
        ? readCalls(null, signal) : joinedCalls(previous, answer);
}
