// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AnimatedNumber, tweenMs } from "./AnimatedNumber";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const format = (n: number) => n.toLocaleString("en");
let root: Root;
let box: HTMLElement;

function reduce(on: boolean) {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: on && q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {} }));
}
const seen = () => box.querySelector("[data-animated-number]")!;
const heard = () => box.querySelector(".sr-only")!.textContent;
const show = (value: number) => act(() => root.render(<AnimatedNumber value={value} format={format} />));

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "requestAnimationFrame", "cancelAnimationFrame", "performance"] });
  box = document.createElement("div");
  root = createRoot(box);
});
afterEach(() => {
  act(() => root.unmount());
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("AnimatedNumber", () => {
  it("shows the value at once on first render, with no count-up", () => {
    reduce(false);
    show(1234);
    expect(seen().textContent).toBe("1,234");
    expect(seen().className).not.toContain("text-proved");
  });

  it("counts over to a new value, then marks it for a moment", () => {
    reduce(false);
    show(100);
    show(200);
    act(() => vi.advanceTimersByTime(tweenMs / 2));
    const mid = Number(seen().textContent);
    expect(mid).toBeGreaterThan(100);
    expect(mid).toBeLessThan(200);
    expect(heard()).toBe("200");
    act(() => vi.advanceTimersByTime(tweenMs));
    expect(seen().textContent).toBe("200");
    expect(seen().className).toContain("text-proved");
    act(() => vi.advanceTimersByTime(1_000));
    expect(seen().className).not.toContain("text-proved");
  });

  // Regression: money counted in cents showed "$357.59" on its way from $175 to $375.
  it("shows only whole steps on the way, and the exact value at the end", () => {
    reduce(false);
    const cents = (n: number) => `$${(n / 100).toFixed(2)}`;
    const money = (v: number) => act(() => root.render(<AnimatedNumber value={v} format={cents} step={100} />));
    money(17_500);
    money(37_550);
    act(() => vi.advanceTimersByTime(tweenMs / 3));
    expect(seen().textContent).toMatch(/\.00$/);
    act(() => vi.advanceTimersByTime(tweenMs));
    expect(seen().textContent).toBe("$375.50");
  });

  it("jumps with no colour under reduced motion", () => {
    reduce(true);
    show(5);
    show(9);
    act(() => vi.advanceTimersByTime(20));
    expect(seen().textContent).toBe("9");
    expect(seen().className).not.toContain("text-proved");
  });
});
