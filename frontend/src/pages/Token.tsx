import { type FormEvent, useEffect, useRef, useState } from 'react';
import { Button } from '../ui/Button';
import { Field } from '../ui/Field';
import styles from './Token.module.css';

export interface TokenProps {
    /** While the token that was sent is checked. */
    waiting: boolean;
    /** Why the one sent before will not do. */
    refusal?: string;
    onSend: (token: string) => void;
}

export function Token({ waiting, refusal, onSend }: TokenProps) {
    const [token, setToken] = useState('');
    const input = useRef<HTMLInputElement>(null);
    useEffect(() => {
        if (waiting) return;
        input.current?.focus();
        // What was refused gives way to what is typed next.
        input.current?.select();
    }, [waiting]);
    const send = (event: FormEvent) => {
        event.preventDefault();
        if (token && !waiting) onSend(token);
    };
    return (
        <main>
            <form className={styles.form} onSubmit={send}>
                <h1 tabIndex={-1}>This console asks for its token</h1>
                <Field label="Token" type="password" inputRef={input} value={token}
                    onChange={setToken} error={refusal} />
                <div><Button kind="main" submit blocked={waiting}>Open</Button></div>
            </form>
        </main>
    );
}
