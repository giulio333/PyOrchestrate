// The agent classes in use: all of them, or the one the address names.
import { useRef } from 'react';
import { Link, useLocation } from 'react-router';
import { isOffline } from '../../api/client';
import { useClasses, useEngine } from '../../api/queries';
import type { EngineState } from '../../api/state';
import { useHeadingAfter } from '../focus';
import pages from '../Overview.module.css';
import { nameIn } from '../search';
import { Class } from './Class';
import { List } from './List';

function Unknown({ id }: { id: string }) {
    // The class may be in use again under the focus.
    const page = useRef<HTMLElement>(null);
    useHeadingAfter(page);
    return (
        <main ref={page}>
            <h1 tabIndex={-1}>There is no agent class called &quot;{id}&quot; in use</h1>
            <p className={pages.hint}><Link to="/agents">Agents</Link></p>
        </main>
    );
}

function Loaded({ data }: { data: EngineState }) {
    const { data: answer, error } = useClasses(data);
    const asked = nameIn(useLocation().pathname, 'agents');
    // Without an answer it is asked again, and the Shell says that nothing answers.
    const refusal = error && !isOffline(error) ? error.message : undefined;
    if (!asked?.name) return <List data={data} answer={answer} error={refusal} />;
    const { name, readable } = asked;
    const missing = answer && !answer.classes.some(entry => entry.id === name);
    if (!readable || missing) return <Unknown id={name} />;
    return <Class key={name} id={name} answer={answer} error={refusal} data={data} />;
}

export function Agents() {
    const { data } = useEngine();
    // The Shell shows the page only with data.
    if (!data) return null;
    // Another orchestrator has other classes: none of the old ones stays.
    return <Loaded key={data.instance} data={data} />;
}
