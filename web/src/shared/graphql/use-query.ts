import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ApiError } from "@/shared/api/api";
import type { Loaded } from "@/shared/api/use-api-data";
import { errorAt, graphql, stableJson, type FieldError, type RequestOptions, type QueryResult } from "./client";
import type { Operation } from "./operation";

export interface UseQueryOptions extends Pick<RequestOptions, "requiredField"> {
  /** How long the answer is reused across pages, in ms, or "max-age" (the answer's Cache-Control). Default one minute. */
  ttl?: number | "max-age";
  /** Show a kept answer past its ttl at once, and ask again behind it (stale while revalidate). */
  swr?: boolean;
  /** Ask again every `poll` ms while the tab is in view, and at once when it comes back into view. */
  poll?: number;
}

export interface QueryState<T> {
  /** Loading, off (503 not_configured), failed, or the data: what `Fetched` shows. */
  state: Loaded<T>;
  /** Fields that failed while the rest came back. */
  errors: readonly FieldError[];
  /** Ask the server again. */
  reload: () => void;
}

const none: readonly FieldError[] = [];

function toLoaded<T>(result: QueryResult<T>): Loaded<T> {
  if (result.ok) return { kind: "ready", data: result.data };
  if (result.error.kind === "not_configured") return { kind: "off" };
  return { kind: "error", error: result.error };
}

/**
 * One query for a component or a page. Pass `variables` null to ask nothing yet (the state stays
 * loading). An answer kept from a moment ago shows at once; a poll that fails keeps the last answer.
 */
export function useQuery<T, V>(op: Operation<T, V>, variables: V | null, options: UseQueryOptions = {}): QueryState<T> {
  const key = variables === null ? null : `${op.id}:${stableJson(variables)}`;
  const [fetched, setFetched] = useState<{ key: string; result: QueryResult<T> } | null>(null);
  const [round, setRound] = useState(0);
  const latest = useRef({ op, variables, ttl: options.ttl, swr: options.swr, requiredField: options.requiredField });
  useEffect(() => {
    latest.current = { op, variables, ttl: options.ttl, swr: options.swr, requiredField: options.requiredField };
  });
  const kept = variables === null ? undefined : graphql.peek(op, variables, { stale: options.swr });

  // Every new good answer to this question, whoever asked: a refresh behind a stale answer, a poll, a prime.
  useEffect(() => {
    const { op, variables } = latest.current;
    if (key === null || variables === null) return;
    return graphql.subscribe(op, variables, (result) => setFetched({ key, result }));
  }, [key]);

  useEffect(() => {
    if (key === null) return;
    let live = true;
    const ask = (fresh: boolean) => {
      const { op, variables, ttl, swr, requiredField } = latest.current;
      if (variables === null) return;
      graphql.request(op, variables, { ttl, fresh, swr, requiredField }).then((result) => {
        if (!live) return;
        // A poll that fails leaves what is shown alone.
        setFetched((before) => (!result.ok && fresh && before?.key === key && before.result.ok ? before : { key, result }));
      });
    };
    ask(round > 0);
    if (!options.poll) return () => void (live = false);
    const again = () => document.visibilityState === "visible" && ask(true);
    const timer = window.setInterval(again, options.poll);
    document.addEventListener("visibilitychange", again);
    return () => {
      live = false;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", again);
    };
  }, [key, round, options.poll]);

  const reload = useCallback(() => setRound((n) => n + 1), []);

  // What the server last said for this key wins over the kept copy: it is newer, or it is the same.
  const result = fetched && fetched.key === key ? fetched.result : kept;
  // The same answer gives the same objects, so callers can memoize on them.
  return useMemo(
    () => (result ? { state: toLoaded(result), errors: result.ok ? result.errors : none, reload } : { state: { kind: "loading" } as const, errors: none, reload }),
    [result, reload],
  );
}

/**
 * One field of a page's query as its own state, for a part of the page with its own loading and error
 * UX. A field that came back null with an error under it is that error ("off" for not_configured); null
 * without an error is a 404 not_found, as the REST route would have said.
 */
export function fieldState<T, U>(query: Pick<QueryState<T>, "state" | "errors">, select: (data: T) => U | null | undefined, ...path: (string | number)[]): Loaded<U> {
  const { state, errors } = query;
  if (state.kind !== "ready") return state;
  const value = select(state.data);
  if (value !== null && value !== undefined) return { kind: "ready", data: value };
  const error: ApiError = errorAt(errors, ...path) ?? { kind: "http", status: 404, code: "not_found", message: "" };
  return error.kind === "not_configured" ? { kind: "off" } : { kind: "error", error };
}
