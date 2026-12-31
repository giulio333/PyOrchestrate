// What is not connected: its places under the columns, and the lanes left free for the
// lines of the calls that are only found while it runs.
import type { Box } from './layout';
import type { Line, NodeId } from './model';
import { type Point, Way } from './way';

const GAP = 36;
const CELL = { least: 220, height: 52, step: 60 };
/** From the top of the list to its title: the lines run across in between. */
const CORRIDOR = 40;
const TITLE = 40;

export interface List {
    title: Point & { count: number };
    boxes: Record<NodeId, Box>;
    /** Left of the first column. */
    left: number;
    /** The strip over the title, free of names. */
    corridor: { from: number; to: number };
    bottom: number;
}

/** Row by row, in as many columns as fit: their number does not depend on the names. */
export function placeList(
    ids: NodeId[], { left, right, top }: { left: number; right: number; top: number },
): List | null {
    if (!ids.length) return null;
    const across = Math.max(1, Math.floor((right - left + GAP) / (CELL.least + GAP)));
    const step = (right - left + GAP) / across;
    const first = top + CORRIDOR + TITLE;
    const boxes = Object.fromEntries(ids.map((id, i) => [id, {
        x: left + (i % across) * step, y: first + Math.floor(i / across) * CELL.step,
        width: step - GAP, height: CELL.height,
    }]));
    return {
        title: { x: left, y: top + CORRIDOR, count: ids.length }, boxes, left,
        corridor: { from: top + 4, to: top + CORRIDOR - 8 },
        bottom: first + Math.ceil(ids.length / across) * CELL.step,
    };
}

interface Ground {
    boxes: Record<NodeId, Box>;
    list: List;
    /** Services under the list, that only calls tell of. */
    asked: Set<NodeId>;
    /** Where the lines turn: right of every Route, and left of every Service. */
    after: number;
    before: number;
    /** The start of a call from the columns, and the height it has there. */
    leave: (line: Line) => { way: Way; y: number };
    /** Where a line stops, for its head. */
    head: number;
}

const middle = ({ y, height }: Box) => y + height / 2;

/** The i-th of `of` places `step` apart, or closer where there is less room. */
const spread = (i: number, of: number, step: number, room: number) =>
    i * Math.min(step, room / Math.max(1, of - 1));

interface Start { line: Line; way: Way; y: number; gutter: number | null }

/**
 * Where each call leaves. From the list it goes to the space left of its own column: a
 * lower row runs further out, not to cross the one above.
 */
function startsOf(lines: Line[], { boxes, list, leave }: Ground): Start[] {
    const columns = new Map<number, Line[]>();
    for (const line of lines) {
        const box = list.boxes[line.from];
        if (box) columns.set(box.x, [...columns.get(box.x) ?? [], line]);
    }
    for (const shared of columns.values()) {
        shared.sort((a, b) => boxes[a.from]!.y - boxes[b.from]!.y);
    }
    return lines.map(line => {
        const box = list.boxes[line.from];
        if (!box) return { line, ...leave(line), gutter: null };
        const shared = columns.get(box.x)!;
        const own = shared.filter(item => item.from === line.from);
        const offset = spread(own.indexOf(line), own.length, 8, 24)
            - spread(own.length - 1, own.length, 8, 24) / 2;
        const y = middle(box) + offset;
        return {
            line, way: new Way(box.x - 4, y), y,
            gutter: box.x - 12 - spread(shared.indexOf(line), shared.length, 6, 18),
        };
    });
}

/**
 * The ways of the calls that start in the list, or end under it. They keep to the space
 * between its columns, the strip over its title and the one where all the calls turn, so
 * that they cross no name.
 */
export function waysOfList(lines: Line[], ground: Ground) {
    const { boxes, list: { left, corridor }, asked, after, before } = ground;
    const starts = startsOf(lines, ground);
    // The first to turn is the closest to the list.
    const down = starts.filter(({ line }) => asked.has(line.to))
        .sort((a, b) => boxes[a.line.to]!.y - boxes[b.line.to]!.y);
    const turn = after + Math.min(64, (before - after) * 0.3);
    const up = starts.filter(({ line }) => !asked.has(line.to));
    // The furthest from the turn goes over the others, and turns last.
    const fromLeft = up.filter(({ gutter }) => gutter! <= turn).sort((a, b) => a.gutter! - b.gutter!);
    const fromRight = up.filter(({ gutter }) => gutter! > turn).sort((a, b) => b.gutter! - a.gutter!);
    const height = corridor.to - corridor.from;
    const levels = Math.max(fromLeft.length, fromRight.length) + down.length;
    const level = (i: number) => corridor.from + spread(i, levels, 7, height);
    const side = Math.min(48, (before - after) * 0.25);
    const ways = new Map<string, ReturnType<typeof rise>>();
    const put = (group: Start[], sign: 1 | -1) => group.forEach((start, i) => ways.set(
        start.line.id, rise(start, ground, {
            corridor: level(i), i,
            turn: turn + sign * (6 + spread(group.length - 1 - i, group.length, 14, side)),
        })));
    put(fromLeft, -1);
    put(fromRight, 1);
    down.forEach((start, i) => ways.set(start.line.id, descend(start, ground, {
        corridor: level(levels - 1 - i),
        turn: turn - 6 - spread(fromLeft.length + i, fromLeft.length + down.length, 14, side),
        margin: left - 34 - spread(i, down.length, 5, 14),
    })));
    return ways;
}

/** Up to a Service of the columns, and into it with the wide turn of the other calls. */
function rise(
    { line, way, y, gutter }: Start, { boxes, before, head }: Ground,
    lane: { corridor: number; turn: number; i: number },
) {
    const service = boxes[line.to]!;
    const to = middle(service);
    const tall = Math.min(90, (lane.corridor - to) / 2);
    return way
        .turning([
            { x: gutter!, y }, { x: gutter!, y: lane.corridor },
            { x: lane.turn, y: lane.corridor }, { x: lane.turn, y: to + tall },
        ])
        .sweep({ x: lane.turn, y: to }, { x: before, y: to }).across(service.x - head)
        // Not all at one height: more of them may go to the same Service.
        .label(lane.turn, to + (lane.corridor - to) * (0.65 - 0.15 * (lane.i % 3))).done;
}

/** Down the left side to a Service under the list. */
function descend(
    { line, way, y, gutter }: Start, { boxes, list, head }: Ground,
    lane: { corridor: number; turn: number; margin: number },
) {
    const service = boxes[line.to]!;
    const to = middle(service);
    const end = service.x - head;
    const isFirst = list.boxes[line.from]?.x === list.left;
    const x = gutter ?? lane.turn;
    return way
        .turning([
            ...(isFirst ? [{ x: lane.margin, y }] : [
                { x, y }, { x, y: lane.corridor }, { x: lane.margin, y: lane.corridor },
            ]),
            { x: lane.margin, y: to }, { x: end, y: to },
        ])
        .label((lane.margin + end) / 2, to).done;
}
