// @vitest-environment jsdom
import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ActivityDocument, graphql, type ActivityQuery } from "@/shared/graphql";
import en from "@/shared/i18n/dictionaries/en.json";
import { fakeApi, gql, json, neverAnswers, render as mount, settle } from "@/shared/testing/render";
import { feedVariables } from "../lib/feed";
import { ActivityList } from "./ActivityList";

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

const item = (n: number) => ({
  id: `proved:${n}`, kind: "proved", at: new Date(Date.now() - n * 60_000).toISOString(),
  actor: { handle: `solver${n}`, avatarUrl: null }, subject: { kind: "problem", id: `p${n}`, title: `Problem ${n}` },
  count: 1, countAtLeast: false, firstProof: false, byPipeline: false, amountCents: null,
});
const answer = (items: ReturnType<typeof item>[]): ActivityQuery => ({ activity: { generatedAt: new Date().toISOString(), items } });
const rows = (container: Element) => [...container.querySelectorAll("li[data-activity]")];
function stubReducedMotion(reduce: boolean) {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: reduce && q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {} }));
}

describe("ActivityList", () => {
  it("shows the newest five of the strip's twenty, with the queue link", async () => {
    stubReducedMotion(false);
    const twenty = Array.from({ length: 20 }, (_, i) => item(i + 1));
    const fetch = fakeApi({ "GQL Activity": (_init, variables) => { expect(variables).toEqual(feedVariables); return gql(answer(twenty)); } });
    vi.stubGlobal("fetch", fetch);
    const { container } = await render(<ActivityList copy={en.activity} locale="en" />);
    await settle();
    expect(rows(container)).toHaveLength(5);
    expect(rows(container)[0].textContent).toContain("@solver1 proved Problem 1");
    expect(container.querySelector('a[href="/queue"]')?.textContent).toContain(en.activity.latest.queue);
    expect(rows(container).some((r) => r.classList.contains("arrived"))).toBe(false);
  });

  it("skips unsupported events before selecting the newest five", async () => {
    const unknown = Array.from({ length: 5 }, (_, i) => ({ ...item(i), kind: "future-kind" }));
    const known = [item(5), item(6)];
    vi.stubGlobal("fetch", fakeApi({ "GQL Activity": () => gql(answer([...unknown, ...known])) }));
    const { container } = await render(<ActivityList copy={en.activity} locale="en" />);
    await settle();
    expect(rows(container).map((row) => row.getAttribute("data-activity"))).toEqual(known.map(({ id }) => id));

    await act(async () => graphql.prime(ActivityDocument, feedVariables, answer(unknown)));
    expect(rows(container)).toHaveLength(0);
    expect(container.textContent).toContain(en.activity.empty);
  });

  it("keeps the last rows on a partial GraphQL error and accepts the next successful response", async () => {
    const fetch = fakeApi({ "GQL Activity": () => gql(answer([item(2)])) });
    vi.stubGlobal("fetch", fetch);
    const { container } = await render(<ActivityList copy={en.activity} locale="en" />);
    await settle();

    fetch.mockImplementationOnce(() => Promise.resolve(gql({ activity: null }, [[["activity"], "internal"]])));
    await act(async () => graphql.request(ActivityDocument, feedVariables, { fresh: true }));
    expect(rows(container)[0].textContent).toContain("Problem 2");

    await act(async () => graphql.prime(ActivityDocument, feedVariables, answer([item(1)])));
    expect(rows(container)[0].textContent).toContain("Problem 1");
  });

  it("marks an event that arrives while the page is open", async () => {
    stubReducedMotion(false);
    vi.stubGlobal("fetch", fakeApi({ "GQL Activity": () => gql(answer([item(2), item(3)])) }));
    const { container } = await render(<ActivityList copy={en.activity} locale="en" />);
    await settle();
    // What a poll does: a new answer to the same question reaches every part that shows it.
    await act(async () => graphql.prime(ActivityDocument, feedVariables, answer([item(1), item(2), item(3)])));
    const [first, second] = rows(container);
    expect(first.textContent).toContain("Problem 1");
    expect(first.classList.contains("arrived")).toBe(true);
    expect(second.classList.contains("arrived")).toBe(false);
    expect(first.textContent).not.toContain(en.activity.new);
  });

  it("says New in words under reduced motion", async () => {
    stubReducedMotion(true);
    vi.stubGlobal("fetch", fakeApi({ "GQL Activity": () => gql(answer([item(2)])) }));
    const { container } = await render(<ActivityList copy={en.activity} locale="en" />);
    await settle();
    await act(async () => graphql.prime(ActivityDocument, feedVariables, answer([item(1), item(2)])));
    expect(rows(container)[0].textContent).toContain(en.activity.new);
  });

  it("holds five rows while it loads", async () => {
    vi.stubGlobal("fetch", neverAnswers());
    const { container } = await render(<ActivityList copy={en.activity} locale="en" />);
    expect(container.querySelector("ol[aria-busy]")?.children).toHaveLength(5);
  });

  it("hides itself when the server has no feed", async () => {
    vi.stubGlobal("fetch", fakeApi({ "GQL Activity": () => json(503, { error: { code: "not_configured", message: "off" } }) }));
    const { container } = await render(<ActivityList copy={en.activity} locale="en" />);
    await settle();
    expect(container.innerHTML).toBe("");
  });
});
