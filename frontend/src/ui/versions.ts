/** What the header says of the versions, next to the address of the orchestrator. */
export interface VersionsText {
    shown: string;
    /** Which is which, where what is shown does not say it. */
    spoken?: string;
    differ: boolean;
}

/** The orchestrator may run from another installation than the console. */
export function versionsText(console: string, orchestrator?: string | null): VersionsText {
    // Not the one of the console alone: by the address it would read as its own.
    if (!orchestrator) return { shown: 'version unknown', differ: false };
    if (orchestrator === console) return { shown: orchestrator, differ: false };
    return {
        shown: `${orchestrator} ≠ ${console}`,
        spoken: `orchestrator ${orchestrator}, console ${console}`,
        differ: true,
    };
}
