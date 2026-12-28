import { expect, test } from 'vitest';
import { versionsText } from './versions';

test('one number when the two are the same', () => {
    expect(versionsText('0.3.0', '0.3.0')).toEqual({ shown: '0.3.0', differ: false });
});

test('both, and which is which, when they differ', () => {
    expect(versionsText('0.4.0', '0.3.0')).toEqual({
        shown: '0.3.0 ≠ 0.4.0',
        spoken: 'orchestrator 0.3.0, console 0.4.0',
        differ: true,
    });
});

// Also a console still running from before it told the version.
test.each([null, undefined])('unknown when the orchestrator tells none: %s', none => {
    expect(versionsText('0.3.0', none)).toEqual({ shown: 'version unknown', differ: false });
});
