// The parts of the map, each a link to where it can be seen better.
import { memo, useState } from 'react';
import { Link } from 'react-router';
import { JobMark } from '../../ui/JobMark';
import { useSettled } from '../../ui/motion';
import { ReplicaRing } from '../../ui/ReplicaRing';
import styles from './Map.module.css';
import type { NodeId } from './model';
import type { Part } from './parts';
import type { Sentence } from './sentences';

export function PartMark({ mark, progress }: Pick<Part, 'mark' | 'progress'>) {
    if (mark === undefined) return null;
    return typeof mark === 'string'
        ? <JobMark state={mark} progress={progress} /> : <ReplicaRing {...mark} />;
}

function stateOf({ mark, bad }: Part): string {
    if (typeof mark !== 'object') return '';
    return `${bad ? 'Failing, ' : ''}${mark.ready} of ${mark.desired} ready. `;
}

/** Two names where they are short, else one, and how many are left. */
function Offers({ names }: { names: string[] }) {
    const shown = names.slice(0, names.slice(0, 2).join(', ').length > 20 ? 1 : 2);
    const others = names.length - shown.length;
    return (
        <span className={styles.offers}>
            <span className={styles.names}>{shown.map(name => `${name}()`).join(' ')}</span>
            {others > 0 && <span>+{others}</span>}
        </span>
    );
}

/** What is written on it. A part that leaves is drawn a little longer with this alone. */
function Written({ part }: { part: Part }) {
    const { kind, name, more, bad, mark, progress, where } = part;
    // In the list there is no room for them: they are in the card.
    const offers = where === 'list' ? [] : part.offers;
    if (kind === 'service' || kind === 'config') {
        return (
            <>
                <span className={styles.words}>{name}</span>
                {more && <span className={styles.beside}>{more}</span>}
            </>
        );
    }
    return (
        <>
            {mark !== undefined && (
                <span className={typeof mark === 'string' ? styles.job : styles.ring}>
                    <PartMark mark={mark} progress={progress} />
                </span>
            )}
            <span className={styles.text}>
                <span className={styles.words}>{name}</span>
                {more && <span className={`${styles.more} ${bad ? styles.bad : ''}`}>{more}</span>}
                {offers && offers.length > 0 && <Offers names={offers} />}
            </span>
        </>
    );
}

const placeOf = ({ box: { x, y, width, height } }: Part) => ({ left: x, top: y, width, height });
const classOf = ({ kind, off, where }: Part, more = '') =>
    `${styles.part} ${styles[kind]} ${off ? styles.off : ''} ${where === 'list' ? styles.small : ''} ${more}`;

/** What moved onto a part. */
export type How = 'pointer' | 'focus';

interface PartNodeProps {
    part: Part;
    /** What the map says of it. */
    says: Sentence;
    lit: boolean;
    /** Of a client: it stays lit without being pointed at. */
    kept: boolean;
    /** Where it leads, null for a client. */
    href: string | null;
    /** `where` tells a pointer that moves from a page that moves under it. */
    onPoint: (id: NodeId | null, how: How, where?: string) => void;
    onKeep: (id: NodeId) => void;
}

export const PartNode = memo(function PartNode(
    { part, says, href, lit, kept, onPoint, onKeep }: PartNodeProps,
) {
    const { id, kind, called } = part;
    // That it is a ConfigMap is in its name already.
    const more = kind === 'config' ? '' : part.more;
    // One that was already there when the page was opened does not come in.
    const [arrives] = useState(useSettled());
    const shared = {
        className: classOf(part, arrives ? styles.arrives : ''),
        style: placeOf(part),
        'data-lit': lit || undefined,
        'aria-label': called,
        'aria-description': `${stateOf(part) || (more && `${more}. `)}${says.title} ${says.more}`.trim()
            + (part.offers?.length ? ` Offers ${part.offers.join(', ')}.` : ''),
        onPointerEnter: ({ clientX, clientY }: { clientX: number; clientY: number }) =>
            onPoint(id, 'pointer', `${clientX} ${clientY}`),
        onPointerLeave: () => onPoint(null, 'pointer'),
        onFocus: ({ target }: { target: Element }) => {
            // A press gives the focus too, and would leave it lit.
            if (target.matches(':focus-visible')) onPoint(id, 'focus');
        },
        onBlur: () => onPoint(null, 'focus'),
    };
    const written = <Written part={part} />;
    return href === null
        ? (
            <button type="button" aria-pressed={kept} onClick={() => onKeep(id)} {...shared}>
                {written}
            </button>
        )
        : <Link to={href} {...shared}>{written}</Link>;
});

export function Leaving({ part }: { part: Part }) {
    return (
        <div className={classOf(part, styles.leaves)} style={placeOf(part)} aria-hidden="true">
            <Written part={part} />
        </div>
    );
}
