// @vitest-environment jsdom
import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { graphql, HomeStatsDocument } from "@/shared/graphql";
import en from "@/shared/i18n/dictionaries/en.json";
import { fakeApi, gql, render as mount, settle } from "@/shared/testing/render";
import { HomeNumbers } from "./HomeLive";

// Each render is unmounted after its test: a mounted AnimatedNumber's flash timer (1 s) or the poll would
// otherwise fire after the file ends, when jsdom is gone ("window is not defined", seen once in CI).
const mounted: (() => void)[] = [];
const render: typeof mount = async (...args) => {
  const r = await mount(...args);
  mounted.push(r.unmount);
  return r;
};

afterEach(() => {
  for (const unmount of mounted.splice(0)) unmount();
  graphql.reset();
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

const stats = (solvers: number) => ({ problems: 10, proposedProblems: 5, solvers, answers: 40, bountyCents: 12_500 });
const shown = (container: Element) => [...container.querySelectorAll("dd [data-animated-number]")].map((n) => n.textContent);

describe("HomeNumbers", () => {
  it("shows HomePage's numbers at once and asks nothing more on arrival", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
    const fetch = fakeApi({ "GQL HomePage": () => gql({ stats: stats(7) }), "GQL HomeStats": () => gql({ stats: stats(99) }) });
    vi.stubGlobal("fetch", fetch);
    const { container } = await render(<HomeNumbers copy={en.home.live} locale="en" />);
    await settle();
    expect(shown(container)).toEqual(["15", "7", "40", "$125"]);
    const names = fetch.mock.calls.map(([url]) => new URL(String(url), "http://x").searchParams.get("operationName"));
    expect(names).toEqual(["HomePage"]);
  });

  it("moves to a polled value when it changes", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {} }));
    vi.stubGlobal("fetch", fakeApi({ "GQL HomePage": () => gql({ stats: stats(7) }) }));
    const { container } = await render(<HomeNumbers copy={en.home.live} locale="en" />);
    await settle();
    // What a poll does: a new answer to HomeStats reaches the component.
    await act(async () => graphql.prime(HomeStatsDocument, {}, { stats: stats(8) }));
    await act(async () => new Promise((r) => setTimeout(r, 40)));
    expect(shown(container)[1]).toBe("8");
    expect(container.querySelectorAll(".sr-only")[1].textContent).toBe("8");
  });
});
