// @vitest-environment jsdom
import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import en from "@/shared/i18n/dictionaries/en.json";
import { click, fakeApi, gql, json, render, settle, type } from "@/shared/testing/render";
import { graphql } from "@/shared/graphql";
import { ProposalTable } from "./ProposalTable";

afterEach(() => {
  graphql.reset();
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

const copy = en.proposed.table;
const row = (n: number) => ({ id: `c-00000000000${n}`, title: `Why is problem ${n} hard?`, author: { handle: `author-${n}` }, votes: n, bountyCents: 0, createdAt: "2026-12-15T09:00:00.000Z" });
const table = (over: Record<string, unknown> = {}) => ({
  proposedProblemTable: { rows: [row(1), row(2)], total: 12, page: 2, pages: 2, anyTag: 30, tags: [{ tag: "optics", count: 12 }, { tag: "gravity", count: 4 }], ...over },
});

/** Answers the table's query with `answer`, and keeps each request's variables. */
function serve(answer: (vars: Record<string, unknown>) => unknown = () => table()) {
  const asked: Record<string, unknown>[] = [];
  const fetch = fakeApi({ "GQL ProposalTable": (_, vars) => { asked.push(vars); return gql(answer(vars)); } });
  vi.stubGlobal("fetch", fetch);
  return { asked, fetch };
}

/** An IntersectionObserver that says nothing until the test calls `enter`. */
function stubObserver() {
  const seen: IntersectionObserverCallback[] = [];
  vi.stubGlobal("IntersectionObserver", class {
    constructor(callback: IntersectionObserverCallback) { seen.push(callback); }
    observe() {}
    disconnect() {}
    unobserve() {}
  });
  return { enter: () => act(async () => { for (const cb of seen) cb([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver); }) };
}

describe("ProposalTable", () => {
  it.each([500, 503])("shows a retry after a %s response and loads the page on retry", async (status) => {
    let attempts = 0;
    const fetch = fakeApi({
      "GQL ProposalTable": () => ++attempts === 1
        ? json(status, { error: status === 503 ? "not_configured" : "failed" })
        : gql(table()),
    });
    vi.stubGlobal("fetch", fetch);
    const { container } = await render(<ProposalTable title="Statements" copy={copy} locale="en" />, "/?page=2");
    await settle();
    expect(container.querySelector('[role="alert"]')?.textContent).toContain(copy.error);
    const button = container.querySelector("button");
    expect(button?.textContent).toBe(copy.retry);
    await click(button);
    await settle();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(container.querySelectorAll("tbody tr")).toHaveLength(2);
  });

  it("asks the server once for the page in the address and shows its rows and counts", async () => {
    const { asked, fetch } = serve();
    const { container } = await render(<ProposalTable title="Statements" copy={copy} locale="en" />, "/?q=core&tag=optics&sort=votes&page=2");
    await settle();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(asked).toEqual([{ q: "core", tag: "optics", sort: "votes", page: 2, pageSize: 10 }]);
    const titles = [...container.querySelectorAll("tbody tr td:first-child a")].map((a) => a.textContent);
    expect(titles).toEqual(["Why is problem 1 hard?", "Why is problem 2 hard?"]);
    expect(container.textContent).toContain(copy.range.replace("{from}", "11").replace("{to}", "12").replace("{total}", "12"));
  });

  // Regression: /formalize listed statements already formalized and published (61 on 2026-12-18). It
  // asks for only those still waiting; /submit's list asks for every approved statement.
  it("asks for only the statements still waiting when told to, as /formalize does", async () => {
    const { asked } = serve();
    await render(<ProposalTable title="Statements" copy={copy} locale="en" action="Formalize" waiting />, "/");
    await settle();
    expect(asked).toEqual([{ q: "", tag: "all", sort: "new", page: 1, pageSize: 10, waiting: true }]);
  });

  it("asks nothing until the table nears the viewport", async () => {
    const { enter } = stubObserver();
    const { fetch } = serve();
    const { container } = await render(<ProposalTable title="Statements" copy={copy} locale="en" />);
    await settle();
    expect(fetch).not.toHaveBeenCalled();
    expect(container.querySelector('[role="status"]')?.textContent).toBe(copy.loading);
    await enter();
    await settle();
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("says the list is empty, or that nothing matches a search", async () => {
    serve(() => table({ rows: [], total: 0, page: 1, pages: 1, anyTag: 0, tags: [] }));
    const empty = await render(<ProposalTable title="Statements" copy={copy} locale="en" />);
    await settle();
    expect(empty.container.textContent).toContain(copy.empty);
    empty.unmount();
    const searched = await render(<ProposalTable title="Statements" copy={copy} locale="en" />, "/?q=zzz");
    await settle();
    expect(searched.container.textContent).toContain(copy.noMatch);
  });

  it("asks once for what was typed, not once per key, and keeps the rows on screen meanwhile", async () => {
    const { asked } = serve((vars) => table({ rows: vars.q ? [row(3)] : [row(1), row(2)], page: 1 }));
    const { container } = await render(<ProposalTable title="Statements" copy={copy} locale="en" />);
    await settle();
    const search = container.querySelector('input[type="search"]');
    await type(search, "c");
    await type(search, "co");
    await type(search, "cor");
    expect(container.querySelectorAll("tbody tr")).toHaveLength(2);
    await act(async () => { await new Promise((done) => setTimeout(done, 400)); });
    await settle();
    expect(asked.map((v) => v.q)).toEqual(["", "cor"]);
    expect(container.querySelectorAll("tbody tr")).toHaveLength(1);
  });
});
