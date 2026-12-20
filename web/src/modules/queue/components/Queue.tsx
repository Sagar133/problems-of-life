import { useEffect, useState, type ReactNode } from "react";
import { ChevronRight } from "lucide-react";
import { Link } from "react-router";
import { useApiData } from "@/shared/api";
import { useNow } from "@/shared/time";
import { Badge, Button } from "@/shared/design-system";
import type { Dictionary } from "@/shared/i18n/dictionaries";
import { localePath } from "@/shared/i18n";
import { Fetched } from "@/modules/problems";
import { fetchQueue } from "../lib/queue-api";
import { buildPipelines, waited, type Pipeline } from "../lib/pipelines";
import type { QueueItem, QueueKind, QueuePage } from "../types";

/** How often the page asks again, in milliseconds. */
export const refreshMs = 30_000;
const pageSize = 200;

interface QueueProps {
  copy: Dictionary["queue"];
  load: Dictionary["problems"]["load"];
  locale: string;
  /** Shown under the page's lede, above what waits now: the pipeline stats. */
  insights?: ReactNode;
}

/** Each pipeline on the site as a row of stages with how many wait at each, then the items. Public; asks again every 30 seconds. */
export function Queue({ copy, load, locale, insights }: QueueProps) {
  const [kind, setKind] = useState<QueueKind | "all">("all");
  const [limit, setLimit] = useState(pageSize);
  const [state, reload] = useApiData(() => fetchQueue(kind, limit), `${kind}:${limit}`);
  useEffect(() => {
    const timer = setInterval(reload, refreshMs);
    return () => clearInterval(timer);
  }, [reload]);

  // Keep the last page on screen while a refresh or a filter change loads the next one.
  const [shown, setShown] = useState<QueuePage | null>(null);
  if (state.kind === "ready" && state.data !== shown) setShown(state.data);
  const view = state.kind === "ready" ? state : shown ? ({ kind: "ready", data: shown } as const) : state;
  // The pipelines always show every kind, so keep the last unfiltered page for them while a filter is on.
  const [overview, setOverview] = useState<QueuePage | null>(null);
  if (state.kind === "ready" && kind === "all" && state.data !== overview) setOverview(state.data);

  return (
    <div className="pt-8 sm:pt-12">
      <p className="text-sm font-semibold tracking-wide text-litmus uppercase">{copy.title}</p>
      <h1 className="mt-3 max-w-3xl font-display text-4xl font-bold tracking-tight text-balance sm:text-6xl">{copy.pitch}</h1>
      <p className="mt-4 max-w-2xl text-lg text-muted-foreground sm:mt-5">{copy.lede}</p>
      {insights}
      <h2 className={`font-display text-3xl font-bold ${insights ? "mt-16" : "mt-10"}`}>{copy.nowTitle}</h2>
      <Fetched state={view} reload={reload} copy={load} className="mt-6">
        {(page) => (
          <QueueBody
            copy={copy}
            locale={locale}
            page={page}
            overview={overview ?? page}
            kind={kind}
            onKind={(next) => {
              setKind(next);
              setLimit(pageSize);
            }}
            onMore={() => setLimit((n) => n + pageSize)}
          />
        )}
      </Fetched>
    </div>
  );
}

interface BodyProps {
  copy: Dictionary["queue"];
  locale: string;
  page: QueuePage;
  overview: QueuePage;
  kind: QueueKind | "all";
  onKind: (kind: QueueKind | "all") => void;
  onMore: () => void;
}

function QueueBody({ copy, locale, page, overview, kind, onKind, onMore }: BodyProps) {
  const date = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" });
  const kindName = (k: QueueKind) => copy.kinds[k];
  const stageName = (stage: string, fallback: string) => (copy.stages as Record<string, string>)[stage] ?? fallback;
  const pipelines = buildPipelines(overview, overview.items);
  const groups = page.counts.byStage.filter((g) => kind === "all" || g.kind === kind);
  const byGroup = new Map<string, QueueItem[]>();
  for (const item of page.items) {
    const key = `${item.kind}:${item.stage}`;
    byGroup.set(key, [...(byGroup.get(key) ?? []), item]);
  }
  // "Waiting 3 hours" counts on between refreshes: from the later of the server's time and the reader's clock.
  const now = useNow();
  const clock = new Date(Math.max(now, Date.parse(overview.generatedAt))).toISOString();
  const age = (since: string) => waited(since, clock, locale);
  return (
    <div className="mt-4">
      <p className="text-sm text-muted-foreground">
        <span className="font-semibold text-foreground tabular-nums">{overview.counts.total}</span> {copy.inPipelines}
        {" · "}
        {copy.updated.replace("{time}", date.format(new Date(overview.generatedAt)))}
        {overview.hidden > 0 && <> {copy.hidden.replace("{count}", String(overview.hidden))}</>}
        {overview.truncated && <> {copy.truncated}</>}
      </p>

      <div className="mt-4 divide-y divide-line border-y border-line">
        {pipelines.map((lane) => (
          <PipelineRow key={lane.kind} lane={lane} copy={copy} name={kindName(lane.kind)} stageName={stageName} age={age} selected={kind === lane.kind} onSelect={() => onKind(kind === lane.kind ? "all" : lane.kind)} />
        ))}
      </div>

      <h2 className="mt-14 flex flex-wrap items-center gap-3 font-display text-3xl font-bold">
        <span>{kind === "all" ? copy.listAll : kindName(kind)}</span>
        {kind !== "all" && (
          <Button variant="outline" size="sm" onClick={() => onKind("all")}>{copy.all}</Button>
        )}
      </h2>

      {groups.length === 0 ? (
        <p className="mt-6 border-y border-line py-8 text-muted-foreground">{copy.empty}</p>
      ) : (
        groups.map((group) => {
          const items = byGroup.get(`${group.kind}:${group.stage}`) ?? [];
          return (
            <section key={`${group.kind}:${group.stage}`} data-stage={`${group.kind}:${group.stage}`} className="mt-8">
              <h3 className="flex flex-wrap items-center gap-3 font-display text-xl font-bold">
                <span>{kindName(group.kind)}: {stageName(group.stage, group.label)}</span>
                <Badge variant="outline" className="rounded-sm tabular-nums">{group.count}</Badge>
              </h3>
              <ul className="mt-3 divide-y divide-line border-y border-line">
                {items.map((item) => (
                  <li key={`${item.kind}:${item.id}`} data-item={item.id} className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 py-3 text-sm">
                    <span className="min-w-0 max-w-full break-words font-semibold">
                      {item.link ? <Link to={localePath(locale, item.link)} className="hover:underline">{item.title}</Link> : item.title}
                    </span>
                    <span className="text-muted-foreground">
                      {item.author && <>{copy.by.replace("{handle}", item.author)} · </>}
                      {item.qualityScore !== null && <>{copy.score.replace("{score}", String(item.qualityScore))} · </>}
                      {copy.since.replace("{date}", date.format(new Date(item.since)))}
                    </span>
                  </li>
                ))}
              </ul>
              {items.length < group.count && items.length > 0 && <p className="mt-2 text-sm text-muted-foreground">{copy.moreInGroup}</p>}
            </section>
          );
        })
      )}
      {page.total > page.items.length && (
        <Button variant="outline" className="mt-8" onClick={onMore}>{copy.more}</Button>
      )}
    </div>
  );
}

interface RowProps {
  lane: Pipeline;
  copy: Dictionary["queue"];
  name: string;
  stageName: (stage: string, fallback: string) => string;
  age: (since: string) => string;
  selected: boolean;
  onSelect: () => void;
}

/** One pipeline: its name and total, then its stages in order, each with a count and a bar against the busiest. */
function PipelineRow({ lane, copy, name, stageName, age, selected, onSelect }: RowProps) {
  return (
    <section data-pipeline={lane.kind} aria-label={name} className="grid gap-5 py-6 lg:grid-cols-[16rem_1fr] lg:gap-10">
      <div>
        <Button variant={selected ? "default" : "outline"} size="sm" aria-pressed={selected} onClick={onSelect}>
          {name} <span className="tabular-nums">{lane.total}</span>
        </Button>
        <p className="mt-3 text-sm text-muted-foreground">{copy.pipelines[lane.kind]}</p>
        {lane.oldest && <p className="mt-2 text-sm text-muted-foreground">{copy.oldest.replace("{age}", age(lane.oldest))}</p>}
      </div>
      {lane.stages.length === 0 ? (
        <p className="self-center text-sm text-muted-foreground">{copy.laneEmpty}</p>
      ) : (
        <ol className="flex flex-wrap items-stretch gap-y-4">
          {lane.stages.map((s, i) => (
            <li key={s.stage} data-stage-count={`${lane.kind}:${s.stage}`} className="flex items-stretch">
              {i > 0 && <ChevronRight aria-hidden className="mx-2 mt-3 size-5 shrink-0 self-start text-muted-foreground" />}
              <div className="w-40">
                <p className="font-display text-4xl font-bold tabular-nums">{s.count}</p>
                <div className="mt-2 h-1.5 bg-muted" aria-hidden>
                  <div className="h-full bg-litmus" style={{ width: `${lane.peak > 0 ? Math.max(4, Math.round((s.count / lane.peak) * 100)) : 0}%` }} />
                </div>
                <p className="mt-2 text-sm font-semibold">{stageName(s.stage, s.label)}</p>
                {s.oldest && <p className="text-sm text-muted-foreground">{copy.oldest.replace("{age}", age(s.oldest))}</p>}
              </div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
