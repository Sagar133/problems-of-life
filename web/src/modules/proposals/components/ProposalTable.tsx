import { Search, X } from "lucide-react";
import { Link, useSearchParams } from "react-router";
import { pageWindow } from "@/modules/problems";
import { formatCents } from "@/shared/api";
import { Avatar, AvatarFallback, AvatarImage, Button, Input, Pager, Select, SelectContent, SelectItem, SelectTrigger, SelectValue, Skeleton, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/shared/design-system";
import { localePath } from "@/shared/i18n";
import type { Locale } from "@/shared/i18n/config";
import type { Dictionary } from "@/shared/i18n/dictionaries";
import { useNearViewport } from "@/shared/lazy";
import { useNow } from "@/shared/time";
import { anyTag, parseQueueQuery, queueSorts, useQueuePage, type QueueSort } from "../lib/proposal-table";
import { ageOf } from "../lib/top-submitters";

const avatarOf = (handle: string) => `https://github.com/${encodeURIComponent(handle)}.png?size=48`;

interface ProposalTableProps {
  title: string;
  copy: Dictionary["proposed"]["table"];
  locale: Locale;
  /** A button on each row, for example "Formalize". Without it the table only lists. */
  action?: string;
  /** Only statements still waiting to be formalized (/formalize): the server leaves out the published ones. */
  waiting?: boolean;
}

/**
 * The approved proposed statements: a search, a tag filter, a sort, a table and numbered pages, as on
 * the Solve page. The search, tag, sort and page live in the address, so a view can be shared. Submit
 * and Formalize both show it below the pitch; Formalize adds a button on each row. It asks the server
 * for one page (useQueuePage) once it nears the viewport, and again when the page or a filter changes.
 */
export function ProposalTable(props: ProposalTableProps) {
  const [ref, near] = useNearViewport<HTMLDivElement>();
  return <div ref={ref}><ProposalTableView {...props} near={near} /></div>;
}

function ProposalTableView({ title, copy, locale, action, waiting, near }: ProposalTableProps & { near: boolean }) {
  const [params, setParams] = useSearchParams();
  const query = parseQueueQuery(params);
  const [state, reload] = useQueuePage(query, near, waiting);
  // Ticks every 30 s so "3 hours ago" keeps counting while the page is open.
  const now = useNow();
  const set = (patch: Record<string, string>, replace = false) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(patch)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    if (!("page" in patch)) next.delete("page");
    setParams(next, { replace, preventScrollReset: true });
  };

  if (state.kind === "loading") {
    return (
      <div aria-busy className="mt-6 space-y-3">
        <p role="status" className="sr-only">{copy.loading}</p>
        <Skeleton className="h-5 w-48" />
        <Skeleton className="h-12 w-full rounded-xl" />
        {[0, 1, 2, 3, 4, 5].map((i) => <Skeleton key={i} className="h-9 w-full" />)}
      </div>
    );
  }
  if (state.kind !== "ready") {
    return (
      <div role="alert" className="mt-6 space-y-3 border-y border-line py-8">
        <p className="text-muted-foreground">{copy.error}</p>
        <Button variant="outline" onClick={reload}>{copy.retry}</Button>
      </div>
    );
  }
  const page = state.data;
  const number = new Intl.NumberFormat(locale);
  const tags = page.tags;
  const narrowed = query.q !== "" || query.tag !== anyTag;
  const href = (n: number) => {
    const next = new URLSearchParams(params);
    if (n > 1) next.set("page", String(n)); else next.delete("page");
    const text = next.toString();
    return text ? `?${text}` : "?";
  };

  return (
    <section aria-labelledby="proposal-table" className="mt-6">
      <h2 id="proposal-table" className="font-display text-lg font-bold">{title}</h2>
      <div role="search" aria-label={copy.search} className="mt-3 space-y-3">
        <div className="relative">
          <Search aria-hidden className="pointer-events-none absolute start-4 top-1/2 size-5 -translate-y-1/2 text-muted-foreground" />
          <Input
            type="search"
            value={query.q}
            onChange={(event) => set({ q: event.target.value }, true)}
            aria-label={copy.search}
            placeholder={copy.searchPlaceholder}
            className="h-12 rounded-xl border-line bg-surface ps-12 pe-12 text-base md:text-base dark:bg-surface [&::-webkit-search-cancel-button]:hidden"
          />
          {query.q && (
            <Button type="button" variant="ghost" size="icon-lg" aria-label={copy.clearSearch} onClick={() => set({ q: "" })} className="absolute end-1.5 top-1/2 -translate-y-1/2 rounded-lg text-muted-foreground">
              <X aria-hidden />
            </Button>
          )}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-muted-foreground" aria-live="polite">
          <p>{page.total > 0 && copy.range.replace("{from}", String(page.from)).replace("{to}", String(page.to)).replace("{total}", number.format(page.total))}</p>
          <div className="flex flex-wrap items-center gap-2">
          {tags.length > 2 && (
            <Select value={query.tag} onValueChange={(tag) => set({ tag: tag === anyTag ? "" : tag })}>
              <SelectTrigger aria-label={`${copy.tag}: ${query.tag === anyTag ? copy.any : query.tag}`} className={`h-10 rounded-full px-4 data-[size=default]:h-10 ${query.tag === anyTag ? "border-line bg-surface dark:bg-surface" : "border-litmus/60 bg-litmus-soft text-litmus dark:bg-litmus-soft"}`}>
                <span className={query.tag === anyTag ? "" : "text-litmus"}>{copy.tag}</span>
                <SelectValue><span className="max-w-44 truncate font-semibold">{query.tag === anyTag ? copy.any : query.tag}</span></SelectValue>
              </SelectTrigger>
              <SelectContent position="popper" align="end" className="min-w-56">
                {tags.map((t) => (
                  <SelectItem key={t.value} value={t.value} className="py-2">
                    <span className="flex w-full items-center justify-between gap-6">
                      <span>{t.value === anyTag ? copy.any : t.value}</span>
                      <span className="text-xs text-muted-foreground tabular-nums">{t.count}</span>
                    </span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
          {narrowed && (
            <Button type="button" variant="ghost" size="sm" className="rounded-full text-muted-foreground" onClick={() => setParams(new URLSearchParams(), { preventScrollReset: true })}>
              <X aria-hidden />
              {copy.clear}
            </Button>
          )}
          <Select value={query.sort} onValueChange={(sort) => set({ sort: sort === "new" ? "" : sort })}>
            <SelectTrigger aria-label={`${copy.sort}: ${copy.sorts[query.sort]}`} className="h-10 rounded-full border-line bg-surface px-4 data-[size=default]:h-10 dark:bg-surface">
              <span>{copy.sort}</span>
              <SelectValue><span className="font-semibold text-ink">{copy.sorts[query.sort]}</span></SelectValue>
            </SelectTrigger>
            <SelectContent position="popper" align="end">
              {queueSorts.map((value: QueueSort) => <SelectItem key={value} value={value}>{copy.sorts[value]}</SelectItem>)}
            </SelectContent>
          </Select>
          </div>
        </div>
      </div>

      {page.total === 0 ? (
        <p className="mt-2 border-y border-line py-10 text-muted-foreground">{narrowed ? copy.noMatch : copy.empty}</p>
      ) : (
        <Table className="mt-2 text-sm">
          <TableHeader>
            <TableRow>
              <TableHead className="ps-0">{copy.problem}</TableHead>
              <TableHead>{copy.by}</TableHead>
              <TableHead className="hidden text-end sm:table-cell">{copy.votes}</TableHead>
              <TableHead className="hidden text-end sm:table-cell">{copy.bounty}</TableHead>
              <TableHead>{copy.age}</TableHead>
              {action && <TableHead><span className="sr-only">{action}</span></TableHead>}
            </TableRow>
          </TableHeader>
          <TableBody>
            {page.rows.map((p) => (
              <TableRow key={p.id}>
                <TableCell className="ps-0 whitespace-normal">
                  <Link to={localePath(locale, `/problems/proposed/${p.id}`)} className="font-semibold hover:underline">{p.title}</Link>
                </TableCell>
                <TableCell>
                  <Link to={localePath(locale, `/u/${encodeURIComponent(p.author.handle)}`)} className="flex items-center gap-2 hover:underline">
                    <Avatar className="size-6">
                      <AvatarImage src={avatarOf(p.author.handle)} alt="" />
                      <AvatarFallback className="text-xs">{p.author.handle.slice(0, 1).toUpperCase()}</AvatarFallback>
                    </Avatar>
                    {p.author.handle}
                  </Link>
                </TableCell>
                <TableCell className="hidden text-end tabular-nums sm:table-cell">{number.format(p.votes)}</TableCell>
                <TableCell className="hidden text-end tabular-nums sm:table-cell">{p.bountyCents > 0 ? formatCents(p.bountyCents, locale) : "–"}</TableCell>
                <TableCell className="whitespace-nowrap text-muted-foreground">{ageOf(p.createdAt, locale, now)}</TableCell>
                {action && (
                  <TableCell className="text-end">
                    <Button asChild size="sm" variant="outline"><Link to={localePath(locale, `/problems/proposed/${p.id}`)}>{action}</Link></Button>
                  </TableCell>
                )}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      <div className="mt-6">
        <Pager page={page.page} pages={page.pages} window={pageWindow(page.page, page.pages)} href={href} copy={copy.pager} />
      </div>
    </section>
  );
}
