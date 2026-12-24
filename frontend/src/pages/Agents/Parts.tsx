// What a class has besides its life cycle. What it has none of is not shown.
import type { ReactNode } from 'react';
import type {
    ClassesAnswer, ClassSetting, DescribedCapability, DescribedClass, NamedType, WrittenMethod,
} from '../../api/types';
import { Chip } from '../../ui/Chip';
import pages from '../Overview.module.css';
import styles from './Agents.module.css';
import { Doc } from './Doc';
import { listed, openAt, place } from './words';

const KINDS = { method: null, static: 'Static', class: 'Class method', property: 'Property' };

/** How a method is called, what it gives and where it is written. */
function Signature({ method, children }: { method: WrittenMethod; children?: ReactNode }) {
    const kind = KINDS[method.kind];
    return (
        <div className={styles.line}>
            <b>{method.name}{method.signature}</b>
            {method.returns && <span className={styles.soft}>{method.returns}</span>}
            {children}
            {kind && <Chip>{kind}</Chip>}
            {method.internal && <Chip>Internal</Chip>}
            {method.defined_in && <Chip>In {method.defined_in}</Chip>}
            <span className={styles.where}>{place(method)}</span>
        </div>
    );
}

export function Capabilities({ answer, entry }: { answer: ClassesAnswer; entry: DescribedClass }) {
    const { capabilities } = entry;
    if (!capabilities.length) return null;
    const row = ({ method, description, side_effects, timeout }: DescribedCapability) => {
        const open = openAt(answer, entry, method.name);
        return (
            <li key={method.name}>
                <Signature method={method}>
                    <Chip>{side_effects ? 'Side effects' : 'No side effects'}</Chip>
                </Signature>
                <p className={`${styles.does} ${styles.code}`}>{description}</p>
                <Doc doc={method.doc} of={`${method.name}()`} />
                <p className={styles.does}>
                    Answers within {timeout} s.
                    {open.length > 0 && ` Open over HTTP at ${listed(open)}.`}
                </p>
            </li>
        );
    };
    return (
        <section className={styles.section} aria-labelledby="capabilities">
            <h2 id="capabilities" className={pages.heading}>Capabilities</h2>
            <ul className={styles.stack}>{capabilities.map(row)}</ul>
        </section>
    );
}

export function Methods({ methods }: { methods: WrittenMethod[] }) {
    if (!methods.length) return null;
    return (
        <section className={styles.section} aria-labelledby="methods">
            <h2 id="methods" className={pages.heading}>Methods of its own</h2>
            <ul className={styles.stack}>
                {methods.map(method => (
                    <li key={method.name}>
                        <Signature method={method} />
                        <Doc doc={method.doc} of={method.name} otherwise="No docstring yet." />
                    </li>
                ))}
            </ul>
        </section>
    );
}

function Table({ title, columns, rows, children }: {
    title: string; columns: string[];
    /** The name first. */
    rows: ReactNode[][];
    children?: ReactNode;
}) {
    const id = title.toLowerCase();
    if (!rows.length) return null;
    return (
        <section className={styles.section} aria-labelledby={id}>
            <h2 id={id} className={pages.heading}>{title}</h2>
            <div className={styles.scroll}>
                <table aria-labelledby={id}>
                    <thead>
                        <tr>{columns.map(name => <th key={name} scope="col">{name}</th>)}</tr>
                    </thead>
                    <tbody>
                        {rows.map(([name, ...cells]) => (
                            <tr key={String(name)}>
                                <th scope="row">{name}</th>
                                {cells.map((cell, at) => <td key={columns[at + 1]}>{cell}</td>)}
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
            {children}
        </section>
    );
}

/** The value of the template, or why there is none: one in the code may be a secret. */
function valueOf({ default: value, set_in_code, origin }: ClassSetting): ReactNode {
    if (value !== null) return value;
    const why = set_in_code ? 'Set in code' : origin === 'own' ? 'No default' : 'Not shown';
    return <span className={styles.soft}>{why}</span>;
}

const ORIGINS = {
    own: () => 'Your code',
    template: (template: string) => template,
    changed: (template: string) => `${template}, changed in your code`,
};

export function Settings({ settings }: { settings: ClassSetting[] }) {
    return (
        <Table title="Settings" columns={['Name', 'Type', 'Default', 'From']}
            rows={settings.map(item => [
                item.name, item.type, valueOf(item), ORIGINS[item.origin](item.declared_by),
            ])} />
    );
}

export function Attributes({ attributes }: { attributes: NamedType[] }) {
    return (
        <Table title="Attributes" columns={['Name', 'Type']}
            rows={attributes.map(({ name, type }) => [name, type])}>
            <p className={styles.small}>
                Only those declared in the class. The ones created inside a method are not
                listed.
            </p>
        </Table>
    );
}
