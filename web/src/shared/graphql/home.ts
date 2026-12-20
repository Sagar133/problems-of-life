import { useMemo } from "react";
import type { ApiResult, Loaded } from "@/shared/api";
import { graphql, errorAt, type QueryResult, type RequestOptions } from "./client";
import { HomePageDocument, HomeStatsDocument, type HomePageQuery } from "./generated/operations";
import { fieldState, useQuery, type UseQueryOptions } from "./use-query";

// What the home page shows, as plain functions any component can call, without knowing GraphQL. Every
// one reads the same persisted query, HomePage (modules/landing/graphql/home-page.graphql): the first
// call asks for it by GET ?id=, so Cloudflare and the browser can keep it too, and every other call made
// while it is on its way, or while its answer is fresh, shares that one request and its answer. The
// answer is kept as long as its own Cache-Control says (the server's max-age for those fields), and
// past that it is still given at once while a new one is asked for behind it.
//
// The query has no variables and none of the fields that make an answer uncacheable (titleSlot): keep it
// that way, or every visit asks the server again.

export type HomeData = HomePageQuery;
export type HomeStats = NonNullable<HomePageQuery["stats"]>;
export type HomeRanked = NonNullable<NonNullable<HomePageQuery["top"]>["problems"]>[number];
export type HomeLeader = NonNullable<NonNullable<HomePageQuery["leaderboard"]>["rows"]>[number];
export interface HomeGrandBounties {
  grandBounties: unknown[];
  /** The catalog's titles and states, to look the bounties' pieces up in. */
  items: NonNullable<NonNullable<HomePageQuery["catalog"]>["items"]>;
}

const options: RequestOptions & UseQueryOptions = { ttl: "max-age", swr: true };

/** One piece of the home page's answer: one root field, and what it is shown as. */
interface Piece<T> {
  path: string;
  select: (data: HomeData) => T | null | undefined;
}

const pieces = {
  stats: { path: "stats", select: (d) => d.stats },
  grandBounties: {
    path: "catalogSite",
    select: (d) => (d.catalogSite ? { grandBounties: d.catalogSite.grandBounties ?? [], items: d.catalog?.items ?? [] } : null),
  },
  topProblems: { path: "top", select: (d) => (d.top ? (d.top.problems ?? []) : null) },
  topBounties: { path: "bounty", select: (d) => (d.bounty ? (d.bounty.problems ?? []) : null) },
  leaderboardPreview: { path: "leaderboard", select: (d) => (d.leaderboard ? (d.leaderboard.rows ?? []).slice(0, 5) : null) },
} satisfies Record<string, Piece<unknown>>;

/** The whole answer. */
export function getHome(): Promise<QueryResult<HomeData>> {
  return graphql.request(HomePageDocument, {}, options);
}

async function get<T>({ path, select }: Piece<T>): Promise<ApiResult<T>> {
  const result = await getHome();
  if (!result.ok) return result;
  const value = select(result.data);
  if (value !== null && value !== undefined) return { ok: true, data: value };
  return { ok: false, error: errorAt(result.errors, path) ?? { kind: "http", status: 404, code: "not_found", message: "" } };
}

/** The site's numbers: problems, solvers, answers, the money on bounties. */
export const getHomeStats = () => get<HomeStats>(pieces.stats);
/** The grand bounties, with the catalog's titles and states for their pieces. */
export const getGrandBounties = () => get<HomeGrandBounties>(pieces.grandBounties);
/** The five most-voted problems. */
export const getTopProblems = () => get<HomeRanked[]>(pieces.topProblems);
/** The ranking by bounty: up to 200, biggest first. The money on each grand bounty's pieces comes from it. */
export const getTopBounties = () => get<HomeRanked[]>(pieces.topBounties);
/** The top five by points. */
export const getLeaderboardPreview = () => get<HomeLeader[]>(pieces.leaderboardPreview);

/** Asks for the home page now, for a link's hover or the app's start. Never throws; the answer is kept. */
export function prefetchHome(): void {
  void getHome();
}

/** One piece of the home page for a component: loading, off, failed, or the data. */
export function useHome<T>(select: (data: HomeData) => T | null | undefined, path: string): Loaded<T> {
  const query = useQuery(HomePageDocument, {}, options);
  return useMemo(() => fieldState(query, select, path), [query, select, path]);
}

export const useHomeStats = () => useHome(pieces.stats.select, pieces.stats.path);
export const useGrandBounties = () => useHome(pieces.grandBounties.select, pieces.grandBounties.path);
export const useTopProblems = () => useHome(pieces.topProblems.select, pieces.topProblems.path);
export const useTopBounties = () => useHome(pieces.topBounties.select, pieces.topBounties.path);
export const useLeaderboardPreview = () => useHome(pieces.leaderboardPreview.select, pieces.leaderboardPreview.path);

/** How often the home page's numbers are asked again while the tab is in view. */
export const homeStatsPollMs = 60_000;

/**
 * The home page's numbers, kept fresh: the first answer is HomePage's (no extra request on arrival), then
 * the small HomeStats query every minute. HomePage itself is never polled (it carries the catalog).
 */
export function useLiveHomeStats(): Loaded<HomeStats> {
  const first = useHomeStats();
  const ready = first.kind === "ready";
  // Seed HomeStats with HomePage's numbers once, so its first ask is answered from the cache.
  if (ready && !graphql.peek(HomeStatsDocument, {}, { stale: true })) graphql.prime(HomeStatsDocument, {}, { stats: first.data }, [], homeStatsPollMs);
  const live = useQuery(HomeStatsDocument, ready ? {} : null, { poll: homeStatsPollMs, ttl: homeStatsPollMs, swr: true, requiredField: "stats" });
  const stats = live.state.kind === "ready" ? live.state.data.stats : null;
  return ready && stats ? { kind: "ready", data: stats } : first;
}
