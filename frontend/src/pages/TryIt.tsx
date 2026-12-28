// Calls a capability from a dialog: its arguments on one side, the answer on the other.
import { type FormEvent, useId, useRef, useState } from 'react';
import { ApiError, request } from '../api/client';
import type { DescribedCapability, Schema } from '../api/types';
import { Button } from '../ui/Button';
import { argumentsOf, choicesOf, fieldOf } from './call';
import { valueOf } from './schema';
import styles from './TryIt.module.css';

type Answer =
    | { state: 'none' | 'waiting' | 'asked' }
    | { state: 'refused'; why: string }
    | { state: 'expected'; reason: string; why: string; data: unknown }
    | { state: 'done'; result: unknown; replica: string; ms: number };

function Argument({ name, schema, optional, onWrite }: {
    name: string; schema: Schema; optional: boolean; onWrite: (value: string) => void;
}) {
    const field = fieldOf(schema);
    const type = valueOf(schema).map(([text]) => text).join('');
    return (
        <label className={styles.argument}>
            <span>
                <b>{name}</b>
                <small>{field === 'json' ? 'JSON' : type}{optional && ', optional'}</small>
            </span>
            {field === 'boolean' || field === 'choice' ? (
                <select defaultValue="" onChange={event => onWrite(event.target.value)}>
                    <option value="">{optional ? 'Default' : 'Choose'}</option>
                    {choicesOf(schema).map(choice => <option key={choice}>{choice}</option>)}
                </select>
            ) : field === 'json' ? (
                <textarea rows={4} spellCheck={false}
                    onChange={event => onWrite(event.target.value)} />
            ) : (
                <input inputMode={field === 'number' ? 'decimal' : 'text'} spellCheck={false}
                    onChange={event => onWrite(event.target.value)} />
            )}
        </label>
    );
}

function Result({ answer }: { answer: Answer }) {
    if (answer.state === 'refused') return <p className={styles.refused}>{answer.why}</p>;
    if (answer.state === 'expected') {
        const { reason, why, data } = answer;
        return (
            <>
                <p className={styles.expected}><b>{reason}</b>{why}</p>
                {data !== null
                    && <pre className={styles.result}>{JSON.stringify(data, null, 2)}</pre>}
                <p className={styles.soft}>An expected error of the capability</p>
            </>
        );
    }
    if (answer.state === 'waiting') return <p className={styles.soft}>Waiting for the answer</p>;
    if (answer.state !== 'done') return <p className={styles.soft}>Nothing called yet</p>;
    return (
        <>
            <pre className={styles.result}>{JSON.stringify(answer.result, null, 2)}</pre>
            <p className={styles.soft}>From {answer.replica} in {answer.ms} ms</p>
        </>
    );
}

export function TryIt({ capability, service }: {
    capability: DescribedCapability; service: string;
}) {
    const { method, description, side_effects, timeout, input_schema } = capability;
    const dialog = useRef<HTMLDialogElement>(null);
    const written = useRef<Record<string, string>>({});
    const [answer, setAnswer] = useState<Answer>({ state: 'none' });
    // Every opening starts from an empty form.
    const [opened, setOpened] = useState(0);
    const title = useId();
    const given = Object.entries(input_schema?.properties ?? {});
    const required = new Set(input_schema?.required);

    const open = () => {
        written.current = {};
        setAnswer({ state: 'none' });
        setOpened(count => count + 1);
        dialog.current?.showModal();
    };

    const run = async (event: FormEvent) => {
        event.preventDefault();
        const read = argumentsOf(input_schema ?? {}, written.current);
        if ('wrong' in read) return setAnswer({ state: 'refused', why: read.wrong });
        if (side_effects && answer.state !== 'asked') return setAnswer({ state: 'asked' });
        setAnswer({ state: 'waiting' });
        const from = performance.now();
        try {
            const { result, replica } = await request<{ result: unknown; replica: string }>(
                '/api/invoke',
                { service, capability: method.name, arguments: read.values },
                // Longer than the server waits.
                undefined, (2 * timeout + 10) * 1000);
            const ms = Math.round(performance.now() - from);
            setAnswer({ state: 'done', result, replica, ms });
        } catch (error) {
            const why = (error as Error).message;
            setAnswer(error instanceof ApiError && error.reason !== null
                ? { state: 'expected', reason: error.reason, why, data: error.data }
                : { state: 'refused', why });
        }
    };

    return (
        <>
            <Button onClick={open}>Try it</Button>
            <dialog ref={dialog} className={styles.dialog} aria-labelledby={title}>
                <header className={styles.head}>
                    <div>
                        <h2 id={title}>{method.name}()</h2>
                        <p className={styles.soft}>{description}</p>
                    </div>
                    <Button label="Close" onClick={() => dialog.current?.close()}>✕</Button>
                </header>
                <div className={styles.body}>
                    <form key={opened} className={styles.form} onSubmit={run}>
                        {given.length === 0 && <p className={styles.soft}>No arguments</p>}
                        {given.map(([name, schema]) => (
                            <Argument key={name} name={name} schema={schema}
                                optional={!required.has(name)}
                                onWrite={value => {
                                    written.current[name] = value;
                                    if (answer.state === 'asked') setAnswer({ state: 'none' });
                                }} />
                        ))}
                        {answer.state === 'asked' && (
                            <p className={styles.asks}>
                                It has side effects. Run it on the live Service?
                            </p>
                        )}
                        <Button kind="main" wide submit blocked={answer.state === 'waiting'}>
                            {answer.state === 'asked' ? 'Yes, run it' : 'Run'}
                        </Button>
                    </form>
                    <section className={styles.answer} aria-label="Answer" aria-live="polite">
                        <Result answer={answer} />
                    </section>
                </div>
            </dialog>
        </>
    );
}
