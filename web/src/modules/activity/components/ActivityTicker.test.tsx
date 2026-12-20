// @vitest-environment jsdom
import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import en from "@/shared/i18n/dictionaries/en.json";
import { click, fakeApi, gql, json, neverAnswers, render, settle } from "@/shared/testing/render";
import { ActivityTicker } from "./ActivityTicker";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  document.body.innerHTML = "";
});

const item = (over: Record<string, unknown> = {}) => ({
  id: "proved:1", kind: "proved", at: new Date(Date.now() - 2 * 60_000).toISOString(),
  actor: { handle: "ravi", avatarUrl: null }, subject: { kind: "problem", id: "kepler", title: "Kepler's third law" },
  count: 1, countAtLeast: false, firstProof: false, byPipeline: false, amountCents: null, ...over,
});

const feed = (items: unknown[]) => ({ "GQL Activity": () => gql({ activity: { generatedAt: new Date().toISOString(), items } }) });

/** Lets the strip measure itself (it does so in an animation frame). */
async function measured(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 40));
  });
}

const strip = (container: Element) => container.querySelector('section[aria-label="Live activity"]');

function stubWidths(list = 900, viewport = 300) {
  vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockImplementation(function (this: HTMLElement) {
    return this.classList.contains("activity-viewport") ? viewport : list;
  });
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
    return this.classList.contains("activity-viewport") ? viewport : list;
  });
}

function stubReducedMotion(reduce: boolean) {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: reduce && q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {} }));
}

describe("ActivityTicker", () => {
  it("shows each item as a sentence with links to the person and the problem", async () => {
    vi.stubGlobal("fetch", fakeApi(feed([item()])));
    const { container } = await render(<ActivityTicker copy={en.activity} locale="en" />, "/problems");
    await settle();
    const text = strip(container)!.textContent ?? "";
    expect(text).toContain("@ravi proved Kepler's third law");
    const links = [...container.querySelectorAll("a")].map((a) => a.getAttribute("href"));
    expect(links).toContain("/u/ravi");
    expect(links).toContain("/problems/kepler");
  });

  it("tags a first proof and gives the time", async () => {
    vi.stubGlobal("fetch", fakeApi(feed([item({ firstProof: true })])));
    const { container } = await render(<ActivityTicker copy={en.activity} locale="en" />, "/");
    await settle();
    expect(strip(container)!.textContent).toContain(en.activity.firstProof);
    expect(container.querySelector("time")?.getAttribute("datetime")).toBeTruthy();
  });

  it("says how many in a burst, and a burst past the read with a plus", async () => {
    vi.stubGlobal("fetch", fakeApi(feed([
      item({ id: "a", kind: "proposed", count: 7, subject: { kind: "proposal", id: "c-aaaaaaaaaaa1", title: "Idea" } }),
      item({ id: "b", kind: "proposed", count: 200, countAtLeast: true, subject: { kind: "proposal", id: "c-aaaaaaaaaaa2", title: "Other" } }),
    ])));
    const { container } = await render(<ActivityTicker copy={en.activity} locale="en" />, "/");
    await settle();
    const text = strip(container)!.textContent ?? "";
    expect(text).toContain("@ravi proposed 7 problems, latest Idea");
    expect(text).toContain("@ravi proposed 200+ problems, latest Other");
  });

  it("a pipeline formalization has no person's link", async () => {
    vi.stubGlobal("fetch", fakeApi(feed([item({ kind: "formalized", byPipeline: true, actor: null, count: 3,
      subject: { kind: "problem", id: "kepler", title: "Kepler" } })])));
    const { container } = await render(<ActivityTicker copy={en.activity} locale="en" />, "/");
    await settle();
    expect(strip(container)!.textContent).toContain("The pipeline stated 3 problems in totum, latest Kepler");
    expect(container.querySelector('a[href="/u/ravi"]')).toBeNull();
  });

  it("a funded bounty shows its amount", async () => {
    vi.stubGlobal("fetch", fakeApi(feed([item({ kind: "funded", amountCents: 2500, subject: { kind: "problem", id: "kepler", title: "Kepler" } })])));
    const { container } = await render(<ActivityTicker copy={en.activity} locale="en" />, "/");
    await settle();
    expect(strip(container)!.textContent).toContain("@ravi added $25 to the bounty on Kepler");
  });

  it("renders nothing on the sign-in and welcome pages, and asks for nothing", async () => {
    for (const path of ["/login", "/welcome"]) {
      const fetch = fakeApi(feed([item()]));
      vi.stubGlobal("fetch", fetch);
      const { container, unmount } = await render(<ActivityTicker copy={en.activity} locale="en" />, path);
      await settle();
      expect(container.innerHTML).toBe("");
      expect(fetch).not.toHaveBeenCalled();
      unmount();
    }
  });

  it("holds the strip's height while it loads", async () => {
    vi.stubGlobal("fetch", neverAnswers());
    const { container } = await render(<ActivityTicker copy={en.activity} locale="en" />, "/");
    expect(strip(container)!.textContent).toContain(en.activity.live);
    expect(strip(container)!.querySelector(".h-9")).not.toBeNull();
  });

  it("says the empty state when there is nothing yet", async () => {
    vi.stubGlobal("fetch", fakeApi(feed([])));
    const { container } = await render(<ActivityTicker copy={en.activity} locale="en" />, "/");
    await settle();
    expect(strip(container)!.textContent).toContain(en.activity.empty);
  });

  it("renders nothing when the server has no feed (503 not_configured)", async () => {
    vi.stubGlobal("fetch", fakeApi({
      "GQL Activity": () => json(503, { error: { code: "not_configured", message: "off" } }),
    }));
    const { container } = await render(<ActivityTicker copy={en.activity} locale="en" />, "/");
    await settle();
    expect(container.querySelector("section")).toBeNull();
  });

  it("hides the loading strip after a GraphQL field error", async () => {
    vi.stubGlobal("fetch", fakeApi({
      "GQL Activity": () => gql({ activity: null }, [[["activity"], "internal"]]),
    }));
    const { container, unmount } = await render(<ActivityTicker copy={en.activity} locale="en" />);
    await settle();
    expect(strip(container)).toBeNull();
    unmount();
  });

  it("does not announce itself to screen readers, and labels its region", async () => {
    vi.stubGlobal("fetch", fakeApi(feed([item()])));
    const { container } = await render(<ActivityTicker copy={en.activity} locale="en" />, "/");
    await settle();
    expect(strip(container)!.getAttribute("aria-label")).toBe(en.activity.label);
    expect(container.querySelector("[aria-live]")).toBeNull();
  });

  it("moves when the items are wider than the strip, with a copy that is hidden from screen readers", async () => {
    stubWidths(900, 300);
    stubReducedMotion(false);
    vi.stubGlobal("fetch", fakeApi(feed([item(), item({ id: "b", subject: { kind: "problem", id: "orbit", title: "Orbit" } })])));
    const { container } = await render(<ActivityTicker copy={en.activity} locale="en" />, "/");
    await settle();
    await measured();
    const lists = container.querySelectorAll(".activity-track > ul");
    expect(lists.length).toBe(2);
    expect(lists[1].getAttribute("aria-hidden")).toBe("true");
    expect([...lists[1].querySelectorAll("a")].every((a) => a.getAttribute("tabindex") === "-1")).toBe(true);
    expect(container.querySelector('button[aria-label="' + en.activity.pause + '"]')).not.toBeNull();
  });

  it("the pause button stops the strip and says what it will do", async () => {
    stubWidths(900, 300);
    stubReducedMotion(false);
    vi.stubGlobal("fetch", fakeApi(feed([item()])));
    const { container } = await render(<ActivityTicker copy={en.activity} locale="en" />, "/");
    await settle();
    await measured();
    const button = container.querySelector("button") as HTMLButtonElement;
    expect(button.getAttribute("aria-pressed")).toBe("false");
    await click(button);
    expect(button.getAttribute("aria-pressed")).toBe("true");
    expect(button.getAttribute("aria-label")).toBe(en.activity.play);
    expect(container.querySelector(".activity-track")?.getAttribute("data-paused")).toBe("true");
  });

  it.each(["button", "hover", "focus"])("applies queued and incoming updates during a %s pause", async (pause) => {
    stubWidths();
    stubReducedMotion(false);
    let items = [item()];
    const fetch = fakeApi({ "GQL Activity": () => feed(items)["GQL Activity"]() });
    vi.stubGlobal("fetch", fetch);
    const { container, unmount } = await render(<ActivityTicker copy={en.activity} locale="en" />);
    await settle();
    await measured();

    const poll = async (title: string) => {
      items = [item({ subject: { kind: "problem", id: "kepler", title } })];
      await act(async () => document.dispatchEvent(new Event("visibilitychange")));
      await settle();
    };
    const section = strip(container)!;
    const button = section.querySelector("button")!;
    await poll("Queued");
    expect(section.textContent).not.toContain("Queued");

    const link = section.querySelector("a")!;
    if (pause === "button") await click(button);
    if (pause === "hover") act(() => section.dispatchEvent(new MouseEvent("mouseover", { bubbles: true })));
    if (pause === "focus") act(() => link.focus());
    expect(section.querySelector(".activity-track")?.getAttribute("data-paused")).toBe("true");
    expect(section.textContent).toContain("Queued");

    await poll("While paused");
    expect(section.textContent).toContain("While paused");
    if (pause === "button") await click(button);
    if (pause === "hover") act(() => section.dispatchEvent(new MouseEvent("mouseout", { bubbles: true })));
    if (pause === "focus") act(() => link.blur());
    expect(section.querySelector(".activity-track")?.getAttribute("data-paused")).toBeNull();
    expect(section.textContent).toContain("While paused");
    unmount();
  });

  it("resumes scrolling after a feed update removes the focused row", async () => {
    stubWidths();
    let items = [item()];
    vi.stubGlobal("fetch", fakeApi({ "GQL Activity": () => feed(items)["GQL Activity"]() }));
    const { container, unmount } = await render(<ActivityTicker copy={en.activity} locale="en" />);
    await settle();
    await measured();
    act(() => container.querySelector("a")!.focus());
    expect(container.querySelector(".activity-track")?.getAttribute("data-paused")).toBe("true");

    items = [item({ id: "replacement" })];
    await act(async () => document.dispatchEvent(new Event("visibilitychange")));
    await settle();
    await measured();
    expect(document.activeElement).toBe(document.body);
    expect(container.querySelector(".activity-track")?.getAttribute("data-paused")).toBeNull();
    unmount();
  });

  it("takes new items immediately after an unsupported-only feed", async () => {
    stubWidths();
    let items = [item()];
    vi.stubGlobal("fetch", fakeApi({ "GQL Activity": () => feed(items)["GQL Activity"]() }));
    const { container, unmount } = await render(<ActivityTicker copy={en.activity} locale="en" />);
    await settle();
    await measured();
    const section = strip(container)!;
    expect(section.querySelector(".activity-track")).not.toBeNull();

    items = [item({ kind: "future-kind" })];
    await act(async () => document.dispatchEvent(new Event("visibilitychange")));
    await settle();
    act(() => section.dispatchEvent(new MouseEvent("mouseover", { bubbles: true })));
    act(() => section.dispatchEvent(new MouseEvent("mouseout", { bubbles: true })));
    expect(strip(container)?.textContent).toContain(en.activity.empty);
    expect(container.querySelector(".activity-track")).toBeNull();

    items = [item({ subject: { kind: "problem", id: "orbit", title: "Orbit" } })];
    await act(async () => document.dispatchEvent(new Event("visibilitychange")));
    await settle();
    expect(strip(container)?.textContent).toContain("Orbit");
    unmount();
  });

  it("remeasures when reduced motion is disabled", async () => {
    stubWidths();
    const media = Object.assign(new EventTarget(), { matches: true });
    vi.stubGlobal("matchMedia", () => media);
    vi.stubGlobal("fetch", fakeApi(feed([item()])));
    const { container, unmount } = await render(<ActivityTicker copy={en.activity} locale="en" />);
    await settle();
    expect(container.querySelector(".activity-track")).toBeNull();
    await act(async () => {
      media.matches = false;
      media.dispatchEvent(new Event("change"));
    });
    await measured();
    expect(container.querySelector(".activity-track")).not.toBeNull();
    unmount();
  });

  it("with reduced motion, shows one item and moves to the next every six seconds", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: false });
    stubReducedMotion(true);
    vi.stubGlobal("fetch", fakeApi(feed([
      item({ subject: { kind: "problem", id: "kepler", title: "First" } }),
      item({ id: "new", kind: "future-kind" }),
      item({ id: "b", subject: { kind: "problem", id: "orbit", title: "Second" } }),
    ])));
    const { container } = await render(<ActivityTicker copy={en.activity} locale="en" />, "/");
    await settle();
    expect(container.querySelector(".activity-track")).toBeNull();
    expect(strip(container)!.textContent).toContain("First");
    expect(strip(container)!.textContent).not.toContain("Second");
    await act(async () => {
      vi.advanceTimersByTime(6_000);
    });
    expect(strip(container)!.textContent).toContain("Second");
  });
});
