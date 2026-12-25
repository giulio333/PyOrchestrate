// What stays lit while a part of the map is pointed at.
import type { Line, MapModel, NodeId } from './model';

export interface Lit { nodes: ReadonlySet<NodeId>; lines: ReadonlySet<string> }

/** A Service and its workload are shown as one: each with what comes with it. */
function together({ rows }: MapModel): (id: NodeId) => NodeId[] {
    const groups = new Map<NodeId, NodeId[]>();
    for (const { workload, services } of rows) {
        if (workload === null) continue;
        const group = [`workload:${workload}`, ...services.map(({ name }) => `service:${name}`)];
        group.forEach(id => groups.set(id, group));
    }
    return id => groups.get(id) ?? [id];
}

const COMMANDS = 'door:commands';

/** The part, its lines and what is at the other end of each. */
export function lit(model: MapModel, node: NodeId): Lit {
    const mates = together(model);
    const own = new Set(mates(node));
    const touches = ({ from, to, kind }: Line) => (kind === 'direct'
        // It passes through the door, and goes around the Services.
        ? [from, to, COMMANDS].includes(node) : own.has(from) || own.has(to));
    const lines = model.lines.filter(touches);
    const comes = new Set(lines.filter(line => line.kind === 'direct').map(line => line.from));
    lines.push(...model.lines.filter(line => line.to === COMMANDS && comes.has(line.from)));

    const nodes = new Set(own);
    for (const { from, to, kind } of lines) {
        nodes.add(from);
        // Who is called directly is not reached through its Service.
        (kind === 'direct' ? [to] : mates(to)).forEach(id => nodes.add(id));
    }
    return { nodes, lines: new Set(lines.map(line => line.id)) };
}
