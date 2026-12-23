// How the console writes what it reads.

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** `14:09` in the zone of the browser, `22 Dec 14:09` on another day than `now`. */
export function time(t: number, now: number = Date.now() / 1000): string {
    const date = new Date(t * 1000);
    const two = (value: number) => String(value).padStart(2, '0');
    const clock = `${two(date.getHours())}:${two(date.getMinutes())}`;
    if (date.toDateString() === new Date(now * 1000).toDateString()) return clock;
    return `${date.getDate()} ${MONTHS[date.getMonth()]} ${clock}`;
}
