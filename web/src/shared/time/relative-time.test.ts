import { describe, expect, it } from "vitest";
import { ago } from "./relative-time";

describe("ago", () => {
  const now = Date.parse("2026-12-18T10:10:00.000Z");
  it("says now under a minute", () => {
    expect(ago("2026-12-18T10:09:50.000Z", now, "en")).toBe(new Intl.RelativeTimeFormat("en", { numeric: "auto", style: "short" }).format(0, "second"));
  });
  it("counts minutes, hours and days", () => {
    const f = new Intl.RelativeTimeFormat("en", { numeric: "auto", style: "short" });
    expect(ago("2026-12-18T10:08:00.000Z", now, "en")).toBe(f.format(-2, "minute"));
    expect(ago("2026-12-18T07:10:00.000Z", now, "en")).toBe(f.format(-3, "hour"));
    expect(ago("2026-12-16T10:10:00.000Z", now, "en")).toBe(f.format(-2, "day"));
  });
  it("never goes negative for a time in the future", () => {
    expect(ago("2026-12-18T10:20:00.000Z", now, "en")).toBe(new Intl.RelativeTimeFormat("en", { numeric: "auto", style: "short" }).format(0, "second"));
  });
});
