// The parts that have just gone, for as long as they take to fade.
import { useEffect, useState } from 'react';
import { duration, useSettled } from '../../ui/motion';
import type { Part } from './parts';

export function useLeaving(parts: Part[]): Part[] {
    const settled = useSettled();
    const [shown, setShown] = useState(parts);
    const [gone, setGone] = useState<Part[]>([]);
    if (shown !== parts) {
        setShown(parts);
        const there = new Set(parts.map(part => part.id));
        const left = settled ? shown.filter(part => !there.has(part.id)) : [];
        const back = gone.some(part => there.has(part.id));
        if (left.length || back) {
            setGone([...gone.filter(part => !there.has(part.id)), ...left]);
        }
    }
    useEffect(() => {
        if (!gone.length) return;
        const timer = setTimeout(() => setGone([]), duration('--time-row'));
        return () => clearTimeout(timer);
    }, [gone]);
    return gone;
}
