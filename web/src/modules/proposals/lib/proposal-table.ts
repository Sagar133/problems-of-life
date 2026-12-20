import { useEffect, useState } from "react";
import type { Loaded } from "@/shared/api";
import { fieldState, ProposalTableDocument, useQuery, type ProposalTableQuery } from "@/shared/graphql";

export const queueSorts = ["new", "votes", "bounty", "title"] as const;
export type QueueSort = (typeof queueSorts)[number];
export const queuePageSize = 10;

export const anyTag = "all";

/** How long the search waits after the last key before it asks the server. */
export const searchDelayMs = 300;

export interface QueueQuery {
  q: string;
  /** One tag, or "all". */
  tag: string;
  sort: QueueSort;
  page: number;
}

/** The query from the page's address: anything unknown falls back to the default. */
export function parseQueueQuery(params: URLSearchParams): QueueQuery {
  const sort = params.get("sort") as QueueSort | null;
  const page = Number.parseInt(params.get("page") ?? "1", 10);
  return { q: (params.get("q") ?? "").trim(), tag: params.get("tag") || anyTag, sort: sort && queueSorts.includes(sort) ? sort : "new", page: Number.isFinite(page) && page > 0 ? page : 1 };
}

type Table = NonNullable<ProposalTableQuery["proposedProblemTable"]>;
export type QueueRow = NonNullable<Table["rows"]>[number];

export interface QueuePage {
  rows: QueueRow[];
  total: number;
  page: number;
  pages: number;
  from: number;
  to: number;
  /** The tags to offer, "all" first, each with how many rows picking it would show. */
  tags: { value: string; count: number }[];
}

/**
 * The server's page as the table shows it. The server filters, sorts, cuts the page and counts the tags
 * (proposedProblemTable); this only words the range and puts "all" before the tags. Pure, so it can be tested.
 */
export function queuePage(table: Table, pageSize = queuePageSize): QueuePage {
  const start = (table.page - 1) * pageSize;
  return {
    rows: table.rows ?? [],
    total: table.total,
    page: table.page,
    pages: table.pages,
    from: table.total ? start + 1 : 0,
    to: Math.min(table.total, start + pageSize),
    tags: [{ value: anyTag, count: table.anyTag }, ...(table.tags ?? []).map((t) => ({ value: t.tag, count: t.count }))],
  };
}

/** `value`, once it has stopped changing for `ms`. */
function useSettled<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    if (Object.is(value, settled)) return;
    const timer = window.setTimeout(() => setSettled(value), ms);
    return () => window.clearTimeout(timer);
  }, [value, settled, ms]);
  return settled;
}

/**
 * One page of the table: one request for the query, none until `ask` (the table is near the viewport),
 * the search words only once typing pauses. While the next page loads, the last one stays on screen.
 * With `waiting` (/formalize) the server leaves out statements already formalized and published.
 */
export function useQueuePage(query: QueueQuery, ask: boolean, waiting = false): [Loaded<QueuePage>, () => void] {
  const q = useSettled(query.q, searchDelayMs);
  const variables = ask ? { q, tag: query.tag, sort: query.sort, page: query.page, pageSize: queuePageSize, ...(waiting ? { waiting } : {}) } : null;
  const result = useQuery(ProposalTableDocument, variables);
  const state = fieldState(result, (data) => data.proposedProblemTable, "proposedProblemTable");
  const ready = state.kind === "ready" ? state.data : null;
  const [kept, setKept] = useState(ready);
  if (ready && ready !== kept) setKept(ready);
  if (state.kind === "error" || state.kind === "off") return [state, result.reload];
  const shown = ready ?? kept;
  return [shown ? { kind: "ready", data: queuePage(shown) } : { kind: "loading" }, result.reload];
}
