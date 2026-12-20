// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useArrivals } from "./use-arrivals";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** Renders the hook in a bare root; `result.current` is its last value. */
function renderHook(first: readonly string[] | null, ms?: number) {
  const result = { current: new Set<string>() as ReadonlySet<string> };
  function Probe({ ids }: { ids: readonly string[] | null }) {
    result.current = useArrivals(ids, ms);
    return null;
  }
  const root = createRoot(document.createElement("div"));
  act(() => root.render(<Probe ids={first} />));
  return { result, rerender: ({ ids }: { ids: readonly string[] | null }) => act(() => root.render(<Probe ids={ids} />)) };
}

describe("useArrivals", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  const hook = renderHook;

  it("marks nothing on the first list, even after a loading null", () => {
    const { result, rerender } = hook(null);
    expect(result.current.size).toBe(0);
    rerender({ ids: ["a", "b"] });
    expect(result.current.size).toBe(0);
  });

  it("marks a new id, then drops it after ms", () => {
    const { result, rerender } = hook(["a"]);
    rerender({ ids: ["b", "a"] });
    expect([...result.current]).toEqual(["b"]);
    act(() => vi.advanceTimersByTime(2_999));
    expect(result.current.has("b")).toBe(true);
    act(() => vi.advanceTimersByTime(1));
    expect(result.current.size).toBe(0);
  });

  it("keeps each batch's own timer", () => {
    const { result, rerender } = hook(["a"]);
    rerender({ ids: ["b", "a"] });
    act(() => vi.advanceTimersByTime(2_000));
    rerender({ ids: ["c", "b", "a"] });
    expect([...result.current].sort()).toEqual(["b", "c"]);
    act(() => vi.advanceTimersByTime(1_000));
    expect([...result.current]).toEqual(["c"]);
    act(() => vi.advanceTimersByTime(2_000));
    expect(result.current.size).toBe(0);
  });

  it("counts an id that left and came back as new again", () => {
    const { result, rerender } = hook(["a", "b"]);
    rerender({ ids: ["a"] });
    expect(result.current.size).toBe(0);
    rerender({ ids: ["b", "a"] });
    expect([...result.current]).toEqual(["b"]);
  });

  it("ignores a re-render with the same list", () => {
    const ids = ["a"];
    const { result, rerender } = hook(ids);
    rerender({ ids });
    expect(result.current.size).toBe(0);
  });

  // Regression: a caller that maps its rows to a new array each render used to loop until React gave up.
  it("takes a fresh array with the same ids as the same list", () => {
    let seen: ReadonlySet<string> | null = null;
    function Mapper({ rows }: { rows: { id: string }[] }) {
      seen = useArrivals(rows.map((r) => r.id));
      return null;
    }
    const root = createRoot(document.createElement("div"));
    expect(() => act(() => root.render(<Mapper rows={[{ id: "a" }, { id: "b" }]} />))).not.toThrow();
    act(() => root.render(<Mapper rows={[{ id: "c" }, { id: "a" }, { id: "b" }]} />));
    expect([...seen!]).toEqual(["c"]);
    act(() => root.unmount());
  });
});
