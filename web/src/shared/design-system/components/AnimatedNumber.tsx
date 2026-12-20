import { useEffect, useRef, useState } from "react";
import { useReducedMotion } from "@/shared/time";

/** How long a change takes to count over, in milliseconds. */
export const tweenMs = 600;

interface AnimatedNumberProps {
  value: number;
  format: (n: number) => string;
  /** While counting, show only multiples of this (100 for money in cents: no "$357.59" on the way). The final value is exact. */
  step?: number;
  className?: string;
}

/**
 * A number that moves only when it changes. The first render shows the value as is (it never counts up
 * from zero); a later value counts over from the old one in 600 ms, then the figure is blue for a moment.
 * Under reduced motion it jumps and does not change colour. Screen readers get the final value only.
 */
export function AnimatedNumber({ value, format, step = 1, className }: AnimatedNumberProps) {
  const reduced = useReducedMotion();
  const [shown, setShown] = useState(value);
  const [flash, setFlash] = useState(false);
  // What is on screen now, so a value that lands mid-count starts from there.
  const drawn = useRef(value);

  useEffect(() => {
    const start = drawn.current;
    if (start === value) return;
    if (reduced) {
      // A jump with no colour; a frame keeps the update out of the effect body.
      const frame = requestAnimationFrame(() => {
        drawn.current = value;
        setShown(value);
      });
      return () => cancelAnimationFrame(frame);
    }
    const began = performance.now();
    let frame = 0;
    const step = (time: number) => {
      const t = Math.min(1, (time - began) / tweenMs);
      const eased = 1 - (1 - t) ** 3;
      drawn.current = t >= 1 ? value : start + (value - start) * eased;
      setShown(drawn.current);
      if (t < 1) frame = requestAnimationFrame(step);
      else setFlash(true);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [value, reduced]);

  useEffect(() => {
    if (!flash) return;
    const timer = setTimeout(() => setFlash(false), 1_000);
    return () => clearTimeout(timer);
  }, [flash]);

  // On the way: whole numbers (or whole steps). At the end: the value itself.
  const whole = shown === value ? value : Number.isInteger(value) ? Math.round(shown / step) * step : shown;
  return (
    <span className={className}>
      <span aria-hidden className={`transition-colors duration-1000 ${flash ? "text-proved" : ""}`} data-animated-number>
        {format(whole)}
      </span>
      <span className="sr-only">{format(value)}</span>
    </span>
  );
}
