// A line of the map while it is made.

export interface Point { x: number; y: number }

const round = (value: number) => Math.round(value * 10) / 10;

const CORNER = 26;
/** Where the handles of a curve go for a quarter of a circle. */
const QUARTER = 0.55;

const apart = (a: Point, b: Point) => Math.hypot(b.x - a.x, b.y - a.y);

/** From a point towards another, by a share of the way. */
const towards = (a: Point, b: Point, share: number): Point =>
    ({ x: a.x + (b.x - a.x) * share, y: a.y + (b.y - a.y) * share });

/** A path under way, that knows where it is. */
export class Way {
    readonly #parts: string[];
    #at: Point;
    #label: Point;

    constructor(x: number, y: number) {
        this.#at = { x, y };
        this.#label = this.#at;
        this.#parts = [`M${round(x)} ${round(y)}`];
    }

    /** Straight on, or nothing if it is already there. */
    across(x: number): this {
        if (round(x) !== round(this.#at.x)) this.#parts.push(`H${round(x)}`);
        this.#at = { x, y: this.#at.y };
        return this;
    }

    curve(a: Point, b: Point, to: Point): this {
        this.#parts.push(`C${[a, b, to].map(({ x, y }) => `${round(x)} ${round(y)}`).join(' ')}`);
        this.#at = to;
        return this;
    }

    /** To another height, leaving and arriving level; straight at the same one. */
    slope(x: number, y: number): this {
        if (round(y) === round(this.#at.y)) return this.across(x);
        const { x: x0, y: y0 } = this.#at;
        const half = (x0 + x) / 2;
        return this.curve({ x: half, y: y0 }, { x: half, y }, { x, y });
    }

    /** Out to the left by `reach`, and back at another height. */
    around(reach: number, y: number): this {
        const { x, y: y0 } = this.#at;
        return this.curve({ x: x - reach, y: y0 }, { x: x - reach, y }, { x, y });
    }

    /** From one point to the next, turning before each corner; it stops at the last. */
    turning(points: Point[]): this {
        points.forEach((corner, i) => {
            const next = points[i + 1];
            if (!next) return this.#straight(corner);
            const [before, after] = [apart(this.#at, corner), apart(corner, next)];
            if (!before || !after) return;
            const radius = Math.min(CORNER, before, after / 2);
            const start = towards(corner, this.#at, radius / before);
            this.#straight(start);
            this.#bend(corner, towards(corner, next, radius / after));
        });
        return this;
    }

    #straight(to: Point): void {
        if (apart(this.#at, to) < 0.1) return;
        this.#parts.push(`L${round(to.x)} ${round(to.y)}`);
        this.#at = to;
    }

    #bend(corner: Point, to: Point): void {
        this.curve(towards(this.#at, corner, QUARTER), towards(to, corner, QUARTER), to);
    }

    /** One wide turn from up or down to across, or the other way round. */
    sweep(corner: Point, to: Point): this {
        this.#bend(corner, to);
        return this;
    }

    label(x: number, y: number): this {
        this.#label = { x: round(x), y: round(y) };
        return this;
    }

    get done() {
        return { path: this.#parts.join(''), label: this.#label };
    }
}
