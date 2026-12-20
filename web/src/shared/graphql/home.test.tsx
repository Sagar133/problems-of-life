// @vitest-environment jsdom
import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fakeApi, gql, render, settle } from "@/shared/testing/render";
import { getHomeStats, getLeaderboardPreview, getTopBounties, getTopProblems, homeStatsPollMs, prefetchHome, useHomeStats, useLiveHomeStats, useTopProblems } from "./home";

// The home page's helpers all read one persisted query, HomePage, kept as long as its Cache-Control says.

const answer = (users: number, maxAge = 60) =>
  new Response(
    JSON.stringify({
      data: {
        catalogSite: { grandBounties: [] },
        catalog: { items: [] },
        stats: { solvers: users },
        top: { problems: [{ id: "a", kind: "listed", title: "A" }] },
        bounty: { problems: [] },
        leaderboard: { rows: [{ rank: 1, githubId: 1, handle: "ravi", proved: 2, points: 3 }] },
      },
    }),
    { status: 200, headers: { "content-type": "application/json", "cache-control": `public, max-age=${maxAge}` } },
  );

let users = 0;
let fetch: ReturnType<typeof fakeApi>;
beforeEach(() => {
  users = 0;
  fetch = fakeApi({ "GQL HomePage": () => answer(++users) });
  vi.stubGlobal("fetch", fetch);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

describe("the home page's helpers", () => {
  it("make one GET by id, however many are called together", async () => {
    const [stats, top, bounty, leaders] = await Promise.all([getHomeStats(), getTopProblems(), getTopBounties(), getLeaderboardPreview()]);
    expect(fetch).toHaveBeenCalledTimes(1);
    const url = new URL(String(fetch.mock.calls[0][0]), "http://x");
    expect(url.searchParams.get("operationName")).toBe("HomePage");
    expect(url.searchParams.get("id")).toMatch(/^[0-9a-f]{64}$/);
    expect(url.searchParams.has("variables")).toBe(false);
    expect(stats).toEqual({ ok: true, data: { solvers: 1 } });
    expect(top.ok && top.data.map((p) => p.id)).toEqual(["a"]);
    expect(bounty).toEqual({ ok: true, data: [] });
    expect(leaders.ok && leaders.data[0].handle).toBe("ravi");
  });

  it("reuse the answer within its max-age, and ask again after it", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    prefetchHome();
    expect(await getHomeStats()).toEqual({ ok: true, data: { solvers: 1 } });
    vi.setSystemTime(Date.now() + 59_000);
    expect(await getTopProblems()).toMatchObject({ ok: true });
    expect(fetch).toHaveBeenCalledTimes(1);

    // Past max-age the kept answer is given at once, and a new one is asked for behind it.
    vi.setSystemTime(Date.now() + 2_000);
    expect(await getHomeStats()).toEqual({ ok: true, data: { solvers: 1 } });
    expect(fetch).toHaveBeenCalledTimes(2);
    await vi.waitFor(async () => expect(await getHomeStats()).toEqual({ ok: true, data: { solvers: 2 } }));
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("keep nothing from an answer the server marked no-store", async () => {
    fetch = fakeApi({ "GQL HomePage": () => answer(++users, 0) });
    vi.stubGlobal("fetch", fetch);
    await getHomeStats();
    await getHomeStats();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("keeps expired live statistics visible on a revisit while refreshing them", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    let liveUsers = 8;
    let finishRefresh: (response: Response) => void = () => {};
    const refresh = new Promise<Response>((resolve) => { finishRefresh = resolve; });
    const live = vi.fn(() => liveUsers === 8 ? gql({ stats: { solvers: liveUsers } }) : refresh);
    vi.stubGlobal("fetch", fakeApi({ "GQL HomePage": () => answer(7, 300), "GQL HomeStats": live }));

    function Solvers() {
      const stats = useLiveHomeStats();
      return <p>{stats.kind === "ready" ? stats.data.solvers : "…"}</p>;
    }

    const first = await render(<Solvers />);
    await settle();
    expect(first.container.textContent).toBe("7");
    await act(async () => document.dispatchEvent(new Event("visibilitychange")));
    await settle();
    expect(first.container.textContent).toBe("8");
    first.unmount();

    vi.setSystemTime(Date.now() + homeStatsPollMs + 1);
    liveUsers = 9;
    const revisit = await render(<Solvers />);
    expect(revisit.container.textContent).toBe("8");
    expect(live).toHaveBeenCalledTimes(2);
    await act(async () => finishRefresh(gql({ stats: { solvers: liveUsers } })));
    await settle();
    expect(revisit.container.textContent).toBe("9");

    live.mockImplementationOnce(() => gql({ stats: null }, [[["stats"], "internal"]]));
    await act(async () => document.dispatchEvent(new Event("visibilitychange")));
    expect(revisit.container.textContent).toBe("9");
    revisit.unmount();

    const afterError = await render(<Solvers />);
    expect(afterError.container.textContent).toBe("9");
    afterError.unmount();
  });

  it("give components one request between them, and draw a revisit from the cache at once", async () => {
    function Parts() {
      const stats = useHomeStats();
      const top = useTopProblems();
      return <p>{stats.kind === "ready" ? stats.data.solvers : "…"} {top.kind === "ready" ? top.data.length : "…"}</p>;
    }
    let r = await render(<Parts />);
    await settle();
    expect(r.container.textContent).toBe("1 1");
    expect(fetch).toHaveBeenCalledTimes(1);
    r.unmount();
    r = await render(<Parts />);
    expect(r.container.textContent).toBe("1 1");
    await settle();
    expect(fetch).toHaveBeenCalledTimes(1);
    r.unmount();
  });
});
