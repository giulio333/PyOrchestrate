// The workloads on the Overview: one row for each, with its state and its runs.
import { type FocusEvent, type ReactNode, useLayoutEffect, useRef } from 'react';
import { Link } from 'react-router';
import type { Workload } from '../api/types';
import { Axis } from '../timeline/Axis';
import { HistoryStart } from '../timeline/HistoryStart';
import type { KeptGroup } from '../timeline/linger';
import type { Run } from '../timeline/runs';
import times from '../timeline/Timeline.module.css';
import { type Drawn, lastWords, useTimeline } from '../timeline/useTimeline';
import { Chevron } from '../ui/Chevron';
import { Chip } from '../ui/Chip';
import { JobMark } from '../ui/JobMark';
import { MORPH, useReducedMotion } from '../ui/motion';
import { ReplicaRing } from '../ui/ReplicaRing';
import { Summary } from '../ui/Summary';
import styles from './Board.module.css';
import type { Failure } from './headline';
import { aloneAmong, useMorph } from './morph';
import pages from './Overview.module.css';
import { useKeptRange } from './runsOfEngine';
import { workloadHref } from './search';
import { type Line, lineOf, sectionsOf } from './sections';
import { Strands, type Times } from './Strands';
import { failureWords } from './workloadPage';

/** The name, which is what turns into the title of the page it opens. */
function Name({ name, alone }: { name: string; alone: boolean }) {
    const reduced = useReducedMotion();
    const href = useKeptRange()(workloadHref(name));
    const morph = useMorph(href, alone);
    return (
        <Link to={href} viewTransition={!reduced} className={styles.link}>
            <span title={name} style={morph ? { viewTransitionName: MORPH } : undefined}>{name}</span>
        </Link>
    );
}

function Mark({ mark, progress }: Pick<Line, 'mark' | 'progress'>) {
    return typeof mark === 'string'
        ? <JobMark state={mark} progress={progress} /> : <ReplicaRing {...mark} />;
}

function Row({ workload, line, alone, why, children }: {
    workload: Workload;
    line: Line;
    alone: boolean;
    /** Of one that needs attention, in place of what is under its name. */
    why?: ReturnType<typeof failureWords>;
    /** Its runs, and how many replicas are left out of them. */
    children: ReactNode;
}) {
    return (
        <div className={styles.row} data-workload={workload.name} data-group>
            <Mark {...line} />
            <div className={styles.name}>
                <div className={styles.words}>
                    <Name name={workload.name} alone={alone} />
                    {line.chip && <Chip>{line.chip}</Chip>}
                </div>
                {!why && line.detail && (
                    <div className={styles.detail} title={line.detail}>{line.detail}</div>
                )}
            </div>
            {children}
            <div className={`${styles.state} ${styles[line.tone]}`}>{line.state}</div>
            <Chevron />
            {why && (
                <div className={styles.why}>
                    <span className={styles.reason} title={why.note}>{why.note}</span>
                    {why.more && <span className={styles.more}>{why.more}</span>}
                </div>
            )}
        </div>
    );
}

/** The runs of workloads that are no longer there: a name alone, that opens nothing. */
function Gone({ groups, drawn }: { groups: KeptGroup[]; drawn: Times }) {
    return groups.map(group => (
        <div key={group.name} className={styles.row} data-group inert={group.until !== null}>
            <span />
            <div className={`${styles.name} ${styles.words}`}>
                <span className={styles.gone} title={group.name}>{group.name}</span>
            </div>
            <Lines group={group} drawn={drawn} />
        </div>
    ));
}

function Lines({ group, workload, drawn }: {
    group?: KeptGroup; workload?: Workload; drawn: Times;
}) {
    return (
        <div className={styles.lines} data-empty={!group?.rows.length || undefined}>
            {group && <Strands group={group} workload={workload} times={drawn} />}
            {!!group?.folded && <div className={styles.folded}>and {group.folded} more</div>}
        </div>
    );
}

function Section({ title, count, children }: {
    title: string; count: number; children: ReactNode;
}) {
    if (!count) return null;
    return (
        <section className={styles.section}>
            <h2 className={pages.heading}>
                {title} <span className={styles.count}>{count}</span>
            </h2>
            {children}
        </section>
    );
}

/**
 * A row that goes to another section, or is folded, is another element, and the focus
 * would fall off the page with the old one: it goes to the new one, opening what hides it.
 */
function useLinkKept() {
    const board = useRef<HTMLDivElement>(null);
    const focused = useRef<string | null>(null);
    const nameOf = (element: Element) =>
        element.closest<HTMLElement>('[data-workload]')?.dataset.workload ?? null;
    useLayoutEffect(() => {
        const { activeElement, body } = document;
        if (focused.current === null || (activeElement && activeElement !== body)) return;
        const link = [...board.current!.querySelectorAll('a')]
            .find(item => nameOf(item) === focused.current);
        if (!link) {
            // Gone for good: another of that name must not be given the focus.
            focused.current = null;
            return;
        }
        const fold = link.closest('details');
        if (fold) fold.open = true;
        link.focus({ preventScroll: true });
    });
    return {
        ref: board,
        onFocus: ({ target }: FocusEvent) => {
            focused.current = target.matches('a') ? nameOf(target) : null;
        },
        // Not called for a row that React takes away, and a window that is left
        // keeps the focus where it was.
        onBlur: ({ target }: FocusEvent) => {
            if (document.activeElement !== target) focused.current = null;
        },
    };
}

interface BoardProps extends Drawn {
    workloads: Workload[];
    runs: Run[];
    /** Those that are open. */
    failures: Failure[];
    /** By workload_id, when a Job was seen to end. */
    seen: Record<string, number>;
    /** The choice of the range, which goes with the times. */
    choice: ReactNode;
}

export function Board({ workloads, runs, failures, seen, choice, ...drawn }: BoardProps) {
    // Before the focus of the lines, which has less to give it back to.
    const link = useLinkKept();
    const { kept, times: place, sliding, cut, section } = useTimeline(drawn);
    const { clock, range, onRead } = drawn;
    const now = clock.engine;
    const failed = new Map(failures.map(failure => [failure.name, failure]));
    const { attention, deployments, jobs } = sectionsOf(
        workloads, { failures: failed, runs, seen, now });
    const alone = aloneAmong(workloads);
    const listed = new Set(workloads.map(item => item.name));
    const groups = new Map(kept.map(group => [group.name, group]));
    const gone = kept.filter(group => !listed.has(group.name));
    const lines = { ...place, onRead };
    const row = (item: Workload, why?: ReturnType<typeof failureWords>) => (
        <Row key={item.name} workload={item} alone={alone(item.name)} why={why}
            line={lineOf(item, runs, now, failed.get(item.name))}>
            <Lines group={groups.get(item.name)} workload={item} drawn={lines} />
        </Row>
    );
    return (<>
        <section className={`${times.timeline} ${styles.board}`} {...section}>
            <div className={styles.choice}>{choice}</div>
            <div className={`${times.group} ${styles.axis}`}>
                <div className={times.group}><Axis {...place} sliding={sliding} /></div>
            </div>
            {!kept.some(group => group.rows.length) && cut === null && (
                <p className={styles.empty}>Nothing ran in the last {lastWords(range)}</p>
            )}
            <div className={times.group} {...link}>
                <Section title="Needs attention" count={attention.length}>
                    {attention.map(item =>
                        row(item, failureWords(failed.get(item.name)!, item, now)))}
                </Section>
                <Section title="Deployments" count={deployments.length}>
                    {deployments.map(item => row(item))}
                </Section>
                <Section title="Jobs" count={jobs.count}>
                    {jobs.shown.map(item => row(item))}
                    {jobs.older.length > 0 && (
                        <details className={styles.older}>
                            <Summary>
                                {jobs.older.length} older {jobs.older.length === 1 ? 'job' : 'jobs'}
                            </Summary>
                            {jobs.older.map(item => row(item))}
                        </details>
                    )}
                </Section>
                <Section title="Removed" count={gone.length}>
                    <Gone groups={gone} drawn={lines} />
                </Section>
            </div>
        </section>
        <HistoryStart since={cut} now={now} />
    </>);
}
