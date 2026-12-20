import { useEffect, useMemo, useRef, useState } from "react";

interface Batch {
  key: number;
  ids: readonly string[];
}

/**
 * Ids that were not in the first list this component saw. Each stays "new" for `ms`, then drops out.
 * The first non-null list is the baseline, so opening a page marks nothing. An id that leaves and comes
 * back counts as new again.
 */
export function useArrivals(ids: readonly string[] | null, ms = 3_000): ReadonlySet<string> {
  // State changes during render only when the list itself changes (React's "adjust state while rendering"),
  // so there is no effect that sets state from props.
  // Compared by content, not identity: callers usually pass a fresh array (`rows.map(r => r.id)`) each render.
  const key = ids ? ids.join("\u0000") : null;
  const [list, setList] = useState<string | null>(null);
  const [known, setKnown] = useState<ReadonlySet<string> | null>(null);
  const [batches, setBatches] = useState<readonly Batch[]>([]);
  const [next, setNext] = useState(1);
  if (ids && key !== list) {
    setList(key);
    setKnown(new Set(ids));
    const added = known ? ids.filter((id) => !known.has(id)) : [];
    if (added.length) {
      setBatches([...batches, { key: next, ids: added }]);
      setNext(next + 1);
    }
  }

  // Each batch gets one timer, started when it arrives, that removes it; a later batch never resets an
  // earlier one's. Every timer still waiting stops on unmount.
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());
  useEffect(() => {
    for (const batch of batches) {
      if (timers.current.has(batch.key)) continue;
      timers.current.set(
        batch.key,
        setTimeout(() => {
          timers.current.delete(batch.key);
          setBatches((all) => all.filter((b) => b.key !== batch.key));
        }, ms),
      );
    }
  }, [batches, ms]);
  useEffect(() => {
    const all = timers.current;
    return () => {
      all.forEach(clearTimeout);
      all.clear();
    };
  }, []);

  return useMemo(() => new Set(batches.flatMap((b) => b.ids)), [batches]);
}
