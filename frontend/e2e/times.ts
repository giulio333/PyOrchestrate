// A time as the console writes it: with its date once it is not of today, which
// a run of the tests across midnight makes of what has just happened.
const TIME = String.raw`(\d{1,2} [A-Z][a-z]{2} )?\d\d:\d\d`;

/** The pattern, `<time>` standing for one such time. */
export const timed = (pattern: string) => new RegExp(pattern.replaceAll('<time>', TIME));
