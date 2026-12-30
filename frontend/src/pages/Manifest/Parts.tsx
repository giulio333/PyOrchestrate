// The pieces every section of the form is made of.
import { type ReactNode, useEffect, useId, useLayoutEffect, useRef } from 'react';
import { Choice } from '../../ui/Choice';
import { Fact } from '../../ui/Fact';
import { Field } from '../../ui/Field';
import { naming, Problem } from '../../ui/Labelled';
import { Select, type SelectProps } from '../../ui/Select';
import { focusHeading, focusLost, moveFocus } from '../focus';
import pages from '../Overview.module.css';
import type { Build, Path } from './edits';
import styles from './Manifest.module.css';
import { useKept, useTyped } from './useSent';

/** What can be done to a field or to a resource; `name` says to which. */
export function Action({ name, blocked, onPress, children }: {
    name: string;
    /** As disabled, but the focus stays on it. */
    blocked?: boolean;
    onPress: () => void;
    children: ReactNode;
}) {
    return (
        <button type="button" className={styles.action} aria-label={name}
            aria-disabled={blocked || undefined}
            // The second of a double click is on what the first one brought there.
            onClick={event => { if (!blocked && event.detail < 2) onPress(); }}
            // Held down, a key would remove one thing after the other.
            onKeyDown={event => { if (event.repeat) event.preventDefault(); }}>
            {children}
        </button>
    );
}

/** A field and, under it, what can be done to it. */
export function Row({ children, actions, beside }: {
    children: ReactNode;
    actions?: ReactNode;
    /** The actions are beside the field: only for one of two or three words, without a hint. */
    beside?: boolean;
}) {
    return (
        <div className={`${styles.row} ${beside ? styles.beside : ''}`}>
            {children}
            {actions && <div className={styles.actions}>{actions}</div>}
        </div>
    );
}

/** `place`: what the index knows it by, from `placeOf`; the same for a Resource. */
export function Section({ title, place, children }: {
    title: string; place: string; children: ReactNode;
}) {
    return (
        <section className={styles.section} aria-label={title} data-place={place}>
            <h2 className={pages.heading} tabIndex={-1}>{title}</h2>
            {children}
        </section>
    );
}

/** When it goes with the focus in it, the focus goes to the title of its section. */
export function Removable({ className, place, children }: {
    className?: string; place?: string; children: ReactNode;
}) {
    const box = useRef<HTMLDivElement>(null);
    useLayoutEffect(() => {
        const element = box.current!;
        const title = element.closest('section')?.querySelector('h2');
        return () => {
            if (!element.contains(document.activeElement)) return;
            queueMicrotask(() => {
                if (document.activeElement !== document.body) return;
                if (title?.isConnected) moveFocus(title, { preventScroll: true });
                else focusHeading();
            });
        };
    }, []);
    return <div ref={box} className={className} data-place={place}>{children}</div>;
}

export function Resource({ name, state, place, action, children }: {
    name: string;
    /** How it is doing, beside its name. */
    state?: string;
    place: string; action: ReactNode; children?: ReactNode;
}) {
    return (
        <Removable className={styles.resource} place={place}>
            <div className={styles.head}>
                <h3 tabIndex={-1}>{name}</h3>
                {state && <span className={styles.state}>{state}</span>}
                {action}
            </div>
            {children}
        </Removable>
    );
}

interface TextProps {
    path: Path;
    label: string;
    name: string;
    value: string;
    /** The edits that a new text makes. */
    build: (text: string) => Build;
    hint?: string;
    placeholder?: string;
    numeric?: boolean;
}

export function TextField({ path, value, build, ...field }: TextProps) {
    const { text, change, leave, error, multiline } = useTyped(path, value, build);
    return (
        <Field {...field} value={text} onChange={change} onLeave={leave} error={error}
            multiline={multiline} />
    );
}

/** One of several, sent as soon as it is chosen. */
export function ChoiceField({ path, value, build, ...select }:
    Omit<SelectProps, 'onChange'> & { path: Path; build: (value: string) => Build }) {
    const { held, give, leave, error } = useKept(path, value, build);
    return (
        <Select {...select} value={held} onChange={next => void give(next)} onLeave={leave}
            error={error} />
    );
}

/** One of two or three, all in sight; the value may be another that a person wrote. */
export function SwitchField({ path, value, build, label, name, hint, options }: {
    path: Path; value: string; build: (value: string) => Build; label: string; name: string;
    hint?: string; options: { value: string; label: string }[];
}) {
    const id = useId();
    const { held, give, leave, error } = useKept(path, value, build);
    const { 'aria-describedby': describedBy } = naming(id, { hint, error });
    return (
        <Fact label={label} hint={<span id={`${id}hint`}>{hint}</span>}
            error={error && <Problem id={id}>{error}</Problem>}>
            <div className={styles.switch}>
                <Choice label={name} options={options} value={held} describedBy={describedBy}
                    onChange={next => void give(next)} onLeave={leave} />
            </div>
        </Fact>
    );
}

/**
 * The control that comes in the place of what was pressed gets the focus, once what is
 * drawn is what is wanted: not at once, because nothing is drawn while the pointer is
 * down, and not from whoever has gone on to something else meanwhile. A field before a
 * button, also if it is read only: a key pressed once more must do nothing there.
 */
export function useFocusOn(drawn: string) {
    const box = useRef<HTMLDivElement>(null);
    const wanted = useRef<string | null>(null);
    useEffect(() => {
        if (wanted.current !== drawn) return;
        wanted.current = null;
        if (!focusLost() && !box.current?.contains(document.activeElement)) return;
        box.current?.querySelector<HTMLElement>('input, textarea, select, button')?.focus();
    }, [drawn]);
    return {
        box,
        want: (next: string) => { wanted.current = next; },
        /** What was to bring it was not taken; something else may be wanted by now. */
        unwant: (next: string) => { if (wanted.current === next) wanted.current = null; },
    };
}
