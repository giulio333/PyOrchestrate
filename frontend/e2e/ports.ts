// Ports for what a test starts.
import { once } from 'node:events';
import { createServer } from 'node:net';

const EACH = 1000;
// Below those the system hands out by itself, and a thousand for each worker: a port
// found free stays so for the second a program takes to start and listen on it.
const FIRST = 20_000 + EACH * Number(process.env.TEST_PARALLEL_INDEX ?? 0);
// Not from the first one: another run of the tests may be going on.
let next = Math.floor(Math.random() * EACH);

export async function freePort(): Promise<number> {
    for (let tries = 0; tries < EACH; tries += 1) {
        const port = FIRST + next % EACH;
        next += 1;
        const server = createServer().listen(port, '127.0.0.1');
        const free = await once(server, 'listening').then(() => true, () => false);
        if (!free) continue;
        server.close();
        await once(server, 'close');
        return port;
    }
    throw new Error('no port');
}
