// What a class has besides its life cycle. What it has none of is not shown.
import type { ReactNode } from 'react';
import type {
    ClassSetting, DescribedClass, NamedType, WrittenMethod,
} from '../../api/types';
import { Chip } from '../../ui/Chip';
import { Capability } from '../Capability';
import cards from '../Capability.module.css';
import pages from '../Overview.module.css';
import styles from './Agents.module.css';
import { Doc } from './Doc';
import { place } from './words';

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

export function Capabilities({ entry }: { entry: DescribedClass }) {
    const { capabilities } = entry;
    if (!capabilities.length) return null;
    return (
        <section className={styles.section} aria-labelledby="capabilities">
            <h2 id="capabilities" className={pages.heading}>Capabilities</h2>
            <ul className={cards.list}>
                {capabilities.map(capability => (
                    <Capability key={capability.method.name} capability={capability}
                        place={place(capability.method)}>
                        <Doc doc={capability.method.doc} of={`${capability.method.name}()`} />
                    </Capability>
                ))}
            </ul>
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
