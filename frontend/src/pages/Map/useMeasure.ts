// How wide the texts of the map come out in the browser.
import { useEffect, useMemo, useState } from 'react';
import type { Measure } from './layout';

// As in Map.module.css.
const FONTS = {
    pill: ['600 14px', '--font-sans'], route: ['600 13px', '--font-mono'],
    name: ['600 17px', '--font-sans'],
} as const;

function measure(): Measure {
    const context = document.createElement('canvas').getContext('2d')!;
    const root = getComputedStyle(document.documentElement);
    const known = new Map<string, number>();
    return (text, style) => {
        const key = `${style} ${text}`;
        const width = known.get(key);
        if (width !== undefined) return width;
        const [size, family] = FONTS[style];
        context.font = `${size} ${root.getPropertyValue(family)}`;
        const found = Math.ceil(context.measureText(text).width);
        known.set(key, found);
        return found;
    };
}

/** Another one when the font of the page has arrived, as its widths are others. */
export function useMeasure(): Measure {
    const [loaded, setLoaded] = useState(0);
    useEffect(() => {
        const again = () => setLoaded(count => count + 1);
        document.fonts.addEventListener('loadingdone', again);
        return () => document.fonts.removeEventListener('loadingdone', again);
    }, []);
    return useMemo(measure, [loaded]);
}
