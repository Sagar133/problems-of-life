import type { ApiError } from "@/shared/api/api";
import { apiUrl } from "@/shared/site";
import type { Operation } from "./operation";

// The one way the site reads public data: persisted GraphQL queries on /api/graphql (docs/api.md,
// "GraphQL"). A query goes out as GET ?id=<sha256>&operationName=&variables=, so the CDN and the
// browser can cache it; production answers only the ids in the build's manifest
// (dist/graphql/persisted-queries.json). In development the server may not have that manifest: a
// persisted_query_not_found is retried once as a POST with the query text.
//
// Answers are kept in memory by id and variables for `ttl` (one minute unless the caller says), and two
// callers asking the same thing at once share one request. A failed request is never kept.
//
// Sessions, signatures and anything that changes data stay on REST (shared/api).

/** A field that failed while the rest of the answer came back: its path and why. */
export interface FieldError {
  path: (string | number)[];
  message: string;
  error: ApiError;
}

/** What a query gives: the data and any field errors, or why there is no data at all. */
export type QueryResult<T> = { ok: true; data: T; errors: FieldError[] } | { ok: false; error: ApiError };

export interface RequestOptions {
  /**
   * How long an answer is reused, in ms. Default one minute. "max-age": as long as the answer's own
   * Cache-Control says (public, max-age=N), the server's rule for the fields asked; no-store is 0.
   */
  ttl?: number | "max-age";
  /** Ask the server even when an answer is kept; the new answer replaces it. */
  fresh?: boolean;
  /**
   * Stale while revalidate: an answer kept past its ttl is given at once, and a new one is asked for
   * behind it. Hooks and subscribers get the new one when it lands.
   */
  swr?: boolean;
  /** Treat a null root field as a failed request when it is the only data this caller needs. */
  requiredField?: string;
}

interface WireError {
  message?: string;
  path?: (string | number)[];
  extensions?: { code?: string; status?: number; retryAfter?: number | string };
}

const DEFAULT_TTL = 60_000;

/** The HTTP status a REST route would have answered for an error code, for callers that check one. */
export function statusOf(code: string): number {
  if (code === "bad_request" || code.startsWith("invalid_")) return 400;
  if (code === "unauthorized") return 401;
  if (code === "forbidden") return 403;
  if (code.endsWith("not_found") || code.startsWith("unknown_")) return 404;
  if (code === "rate_limited") return 429;
  if (code === "not_configured") return 503;
  return 500;
}

/** An error on the wire as the ApiError every page already handles. */
export function toApiError(error: WireError | undefined, httpStatus?: number): ApiError {
  const code = error?.extensions?.code ?? "";
  if (code === "not_configured") return { kind: "not_configured" };
  if (code === "unauthorized") return { kind: "unauthorized" };
  const status = error?.extensions?.status ?? httpStatus ?? (code ? statusOf(code) : 500);
  const out: ApiError = { kind: "http", status, code, message: error?.message ?? "" };
  if (Number(error?.extensions?.retryAfter) > 0) out.retryAfter = Number(error!.extensions!.retryAfter);
  return out;
}

/** Variables as JSON with sorted keys and no undefined values, so one question is always one cache key. */
export function stableJson(value: unknown): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value) ?? "null";
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  const entries = Object.entries(value as Record<string, unknown>)
    .filter(([, v]) => v !== undefined)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${stableJson(v)}`).join(",")}}`;
}

export interface ClientConfig {
  /** Defaults to the global fetch, read at call time so tests can swap it. */
  fetch?: typeof fetch;
  /** Builds the endpoint's address. Defaults to apiUrl("/api/graphql"). */
  endpoint?: () => string;
  /** Development: the query texts, for the POST fallback. Production leaves it out and sends only ids. */
  texts?: () => Promise<Record<string, string>>;
}

/** One question: its last good answer and when it came, and the request on its way, if any. */
type Entry = { done?: QueryResult<unknown>; doneAt: number; ttl: number; inflight?: Promise<QueryResult<unknown>> };

export interface GraphQLClient {
  request<T, V>(op: Operation<T, V>, variables?: V, options?: RequestOptions): Promise<QueryResult<T>>;
  /**
   * The kept answer, without asking: a page visited a moment ago draws at once. Past its ttl it is
   * undefined, unless `stale` is set.
   */
  peek<T, V>(op: Operation<T, V>, variables?: V, options?: { stale?: boolean }): QueryResult<T> | undefined;
  /** Calls `listener` with every new good answer to this question (a refresh, a poll, a prime). */
  subscribe<T, V>(op: Operation<T, V>, variables: V | undefined, listener: (result: QueryResult<T>) => void): () => void;
  /**
   * Keep `data` as the answer to `op` with `variables`, as if it had been asked: a page whose one query
   * already holds what a part of it would ask for hands it over, and the part asks nothing.
   */
  prime<T, V>(op: Operation<T, V>, variables: V | undefined, data: T, errors?: FieldError[], ttl?: number): void;
  /** Forget every kept answer. */
  reset(): void;
}

export function createClient(config: ClientConfig = {}): GraphQLClient {
  const cache = new Map<string, Entry>();
  const doFetch: typeof fetch = (...args) => (config.fetch ?? fetch)(...args);
  const endpoint = config.endpoint ?? (() => apiUrl("/api/graphql"));

  async function decode<T>(response: Response): Promise<QueryResult<T> | "not_persisted"> {
    let body: { data?: T | null; errors?: WireError[] | null; error?: string; message?: string } | null = null;
    try {
      body = await response.json();
    } catch {
      if (response.ok) return { ok: false, error: { kind: "network" } };
    }
    const errors = body?.errors ?? [];
    if (!response.ok) {
      // A request-level failure (400), or a REST-shaped error from in front of the resolver (429, 503).
      const first: WireError | undefined = errors[0] ?? (body?.error ? { message: body.message, extensions: { code: body.error } } : undefined);
      if (first?.extensions?.code === "persisted_query_not_found") return "not_persisted";
      const error = toApiError(first, response.status);
      const retryAfter = Number(response.headers.get("retry-after"));
      if (error.kind === "http" && retryAfter > 0) error.retryAfter = retryAfter;
      return { ok: false, error };
    }
    if (body?.data == null) return { ok: false, error: toApiError(errors[0]) };
    return {
      ok: true,
      data: body.data,
      errors: errors.map((e) => ({ path: e.path ?? [], message: e.message ?? "", error: toApiError(e) })),
    };
  }

  /** The answer, and its max-age in ms from Cache-Control (0 for no-store or none). */
  const maxAgeOf = (response: Response) => {
    const match = /(?:^|,)\s*max-age=(\d+)/.exec(response.headers.get("cache-control") ?? "");
    return match ? Number(match[1]) * 1000 : 0;
  };

  async function send<T, V>(op: Operation<T, V>, variables: V | undefined, onMaxAge: (ms: number) => void): Promise<QueryResult<T>> {
    const vars = variables && Object.keys(variables).length ? stableJson(variables) : null;
    const params = new URLSearchParams({ id: op.id, operationName: op.name });
    if (vars) params.set("variables", vars);
    try {
      const response = await doFetch(`${endpoint()}?${params}`, { headers: { accept: "application/json" } });
      onMaxAge(maxAgeOf(response));
      const result = await decode<T>(response);
      if (result !== "not_persisted") return result;
      if (!config.texts) return { ok: false, error: { kind: "http", status: 400, code: "persisted_query_not_found", message: op.name } };
      const query = (await config.texts())[op.id];
      const posted = await doFetch(endpoint(), {
        method: "POST",
        headers: { "content-type": "application/json", accept: "application/json" },
        body: JSON.stringify({ query, operationName: op.name, variables: variables ?? {}, extensions: { persistedQuery: { version: 1, sha256Hash: op.id } } }),
      });
      onMaxAge(maxAgeOf(posted));
      const again = await decode<T>(posted);
      return again === "not_persisted" ? { ok: false, error: { kind: "http", status: 400, code: "persisted_query_not_found", message: op.name } } : again;
    } catch {
      return { ok: false, error: { kind: "network" } };
    }
  }

  const keyOf = (op: Operation<unknown, unknown>, variables: unknown) => `${op.id}:${stableJson(variables ?? {})}`;
  const fresh = (entry: Entry | undefined) => !!entry?.done && Date.now() - entry.doneAt < entry.ttl;
  const listeners = new Map<string, Set<(result: QueryResult<unknown>) => void>>();
  const notify = (key: string, result: QueryResult<unknown>) => listeners.get(key)?.forEach((listener) => listener(result));

  return {
    request<T, V>(op: Operation<T, V>, variables?: V, options: RequestOptions = {}) {
      const key = keyOf(op, variables);
      const entry: Entry = cache.get(key) ?? { doneAt: 0, ttl: 0 };
      cache.set(key, entry);
      if (fresh(entry) && !options.fresh) return Promise.resolve(entry.done as QueryResult<T>);
      // A request on its way is shared, even by a fresh ask: it is as fresh as anything.
      if (!entry.inflight) {
        let maxAge = 0;
        const asked = send(op, variables, (ms) => (maxAge = ms)).then((result) => {
          if (entry.inflight === asked) entry.inflight = undefined;
          const field = options.requiredField;
          if (result.ok && field && (result.data as Record<string, unknown>)[field] == null) {
            result = { ok: false, error: errorAt(result.errors, field) ?? { kind: "http", status: 404, code: "not_found", message: "" } };
          }
          // A failure is never kept: an older good answer stays.
          if (result.ok) {
            entry.done = result;
            entry.doneAt = Date.now();
            entry.ttl = options.ttl === "max-age" ? maxAge : (options.ttl ?? DEFAULT_TTL);
            notify(key, result);
          } else if (!entry.done && cache.get(key) === entry) cache.delete(key);
          return result;
        });
        entry.inflight = asked;
      }
      if (options.swr && entry.done && !options.fresh) return Promise.resolve(entry.done as QueryResult<T>);
      return entry.inflight as Promise<QueryResult<T>>;
    },
    peek<T, V>(op: Operation<T, V>, variables?: V, options: { stale?: boolean } = {}) {
      const entry = cache.get(keyOf(op, variables));
      return entry?.done && (options.stale || fresh(entry)) ? (entry.done as QueryResult<T>) : undefined;
    },
    subscribe<T, V>(op: Operation<T, V>, variables: V | undefined, listener: (result: QueryResult<T>) => void) {
      const key = keyOf(op, variables);
      const set = listeners.get(key) ?? new Set();
      listeners.set(key, set);
      const wrapped = listener as (result: QueryResult<unknown>) => void;
      set.add(wrapped);
      return () => {
        set.delete(wrapped);
        if (!set.size) listeners.delete(key);
      };
    },
    prime<T, V>(op: Operation<T, V>, variables: V | undefined, data: T, errors: FieldError[] = [], ttl = DEFAULT_TTL) {
      const key = keyOf(op, variables);
      const entry: Entry = cache.get(key) ?? { doneAt: 0, ttl: 0 };
      if (entry.inflight && !entry.done) return; // a request on its way will answer
      const done: QueryResult<T> = { ok: true, data, errors };
      Object.assign(entry, { done, doneAt: Date.now(), ttl });
      cache.set(key, entry);
      // A page primes while it renders: tell the parts already on screen after that render.
      queueMicrotask(() => notify(key, done));
    },
    reset() {
      cache.clear();
    },
  };
}

/** The site's client. In development it can fall back to sending the query text. */
export const graphql = createClient({
  texts: import.meta.env.DEV ? () => import("./generated/persisted-queries.json").then((m) => m.default as Record<string, string>) : undefined,
});

/** Starts a query and keeps its answer: for a link's hover, or a route loader. */
export function loadQuery<T, V>(op: Operation<T, V>, variables?: V, options?: RequestOptions): Promise<QueryResult<T>> {
  return graphql.request(op, variables, options);
}

/**
 * The errors at or under `from` in a page's answer, with that part of their path replaced by `to`: for
 * priming a component's query with the part of a page's query that answers it.
 */
export function errorsUnder(errors: readonly FieldError[], from: (string | number)[], to: (string | number)[]): FieldError[] {
  return errors.filter((e) => from.every((part, i) => e.path[i] === part)).map((e) => ({ ...e, path: [...to, ...e.path.slice(from.length)] }));
}

/** The first field error at or under `path` (["catalogItem"], ["catalogItem", "bounty"]), or null. */
export function errorAt(errors: readonly FieldError[], ...path: (string | number)[]): ApiError | null {
  const hit = errors.find((e) => path.every((part, i) => e.path[i] === part));
  return hit ? hit.error : null;
}
