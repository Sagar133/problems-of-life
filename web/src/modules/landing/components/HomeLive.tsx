// The live half of the home page: the numbers, the problems with the most votes and the biggest
// bounties, and the top of the leaderboard. Each part fetches on its own and hides itself when the
// server has it switched off, so the home page always renders.

import { ArrowRight } from "lucide-react";
import { Link } from "react-router";
import type { RankedProblem } from "@/modules/ranking";
import { formatCents } from "@/shared/api";
import { AnimatedNumber, Avatar, AvatarFallback, AvatarImage, GitHubIcon, Skeleton } from "@/shared/design-system";
import type { Locale } from "@/shared/i18n";
import type { Dictionary } from "@/shared/i18n/dictionaries";
import { newTab } from "@/shared/site";
import { localePath } from "@/shared/i18n";
import { useLeaderboardPreview, useLiveHomeStats } from "@/shared/graphql";
import { useHomeFunded, useHomeTop } from "../lib/home-page";

type Copy = Dictionary["home"]["live"];
const say = (text: string, values: Record<string, string | number>) =>
  Object.entries(values).reduce((out, [key, value]) => out.replaceAll(`{${key}}`, String(value)), text);

const problemHref = (locale: Locale, p: Pick<RankedProblem, "id" | "kind">) =>
  p.kind === "proposed" ? localePath(locale, `/problems/proposed/${p.id}`) : localePath(locale, `/problems/${p.id}`);

/** Five rows shaped like RankedList's while it loads: the place, then bars for the title, the counts and the sum. */
function RankedLoading({ money }: { money: boolean }) {
  const titles = ["w-4/5", "w-3/5", "w-11/12", "w-2/3", "w-3/4"];
  return (
    <ol className="divide-y divide-line border-y border-line" aria-busy>
      {titles.map((width, i) => (
        <li key={width} className="flex items-baseline gap-4 py-3">
          <span className="w-5 shrink-0 text-end text-sm text-muted-foreground tabular-nums">{i + 1}</span>
          <div className="min-w-0 flex-1">
            <p><Skeleton inline className={`h-4 ${width}`} /></p>
            <p className="mt-0.5 text-xs"><Skeleton inline className="h-3 w-28" /></p>
          </div>
          {money && <span className="shrink-0 font-display text-lg"><Skeleton inline className="h-5 w-14" /></span>}
        </li>
      ))}
    </ol>
  );
}

/** Five rows shaped like the leaders' while they load: the rank, then the picture, handle, points and GitHub link in outline. */
function LeadersLoading() {
  const handles = ["w-28", "w-20", "w-32", "w-24", "w-16"];
  return (
    <ol className="divide-y divide-line" aria-busy>
      {handles.map((width, i) => (
        <li key={width} className="flex items-center gap-4 py-3">
          <span className="w-6 text-end font-display text-lg font-bold text-muted-foreground tabular-nums">{i + 1}</span>
          <Skeleton className="size-9 shrink-0 rounded-full" />
          <div className="min-w-0 flex-1">
            <p><Skeleton inline className={`h-4 ${width}`} /></p>
            <p className="text-xs"><Skeleton inline className="h-3 w-16" /></p>
          </div>
          <Skeleton inline className="h-4 w-16" />
          <span className="grid size-10 shrink-0 place-items-center"><Skeleton className="size-4" /></span>
        </li>
      ))}
    </ol>
  );
}

function More({ to, children }: { to: string; children: React.ReactNode }) {
  return (
    <Link to={to} className="mt-4 inline-flex min-h-11 items-center gap-1.5 text-sm font-semibold text-proved underline-offset-4 hover:underline">
      {children}
      <ArrowRight aria-hidden className="size-4 rtl:rotate-180" />
    </Link>
  );
}

/** Four of the site's counts, in one strip. They are asked again every minute and move when they change. */
export function HomeNumbers({ copy, locale }: { copy: Copy; locale: Locale }) {
  const state = useLiveHomeStats();
  // Hidden when the server has stats off or fails; while they load, the labels with a bar for each number.
  if (state.kind === "off" || state.kind === "error") return null;
  const s = state.kind === "ready" ? state.data : null;
  const n = new Intl.NumberFormat(locale);
  const count = (v: number) => n.format(v);
  const money = (v: number) => formatCents(v, locale);
  const figures: [string, number | null, (v: number) => string, number][] = [
    [copy.numbers.problems, s && s.problems + s.proposedProblems, count, 1],
    [copy.numbers.solvers, s && s.solvers, count, 1],
    [copy.numbers.answers, s && s.answers, count, 1],
    [copy.numbers.bounty, s && s.bountyCents, money, 100],
  ];
  return (
    <section aria-label={copy.numbers.label} aria-busy={!s} className="mt-14">
      <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line lg:grid-cols-4">
        {figures.map(([label, value, format, step]) => (
          <div key={label} className="bg-paper p-5">
            <dt className="text-sm text-muted-foreground">{label}</dt>
            <dd className="mt-1 font-display text-3xl font-bold tabular-nums">
              {value === null ? <Skeleton inline className="h-7 w-20" /> : <AnimatedNumber value={value} format={format} step={step} />}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function RankedList({ rows, locale, copy, money }: { rows: RankedProblem[]; locale: Locale; copy: Copy; money: boolean }) {
  return (
    <ol className="divide-y divide-line border-y border-line">
      {rows.map((p, i) => (
        <li key={p.id} className="flex items-baseline gap-4 py-3">
          <span className="w-5 shrink-0 text-end text-sm text-muted-foreground tabular-nums">{i + 1}</span>
          <div className="min-w-0 flex-1">
            <Link to={problemHref(locale, p)} className="line-clamp-2 font-semibold hover:underline hover:underline-offset-4">{p.title}</Link>
            <p className="mt-0.5 text-xs text-muted-foreground">
              {say(copy.votes, { votes: p.votes })} · {say(copy.answers, { answers: p.answers })}
            </p>
          </div>
          {(money || p.bountyCents > 0) && (
            <span className={`shrink-0 font-display text-lg font-bold tabular-nums ${p.bountyCents > 0 ? "text-proved" : "text-muted-foreground"}`}>
              {p.bountyCents > 0 ? formatCents(p.bountyCents, locale) : "—"}
            </span>
          )}
        </li>
      ))}
    </ol>
  );
}

/** The most-voted problems beside the biggest bounties. */
export function HomeProblems({ copy, locale }: { copy: Copy; locale: Locale }) {
  const top = useHomeTop();
  const bounty = useHomeFunded();
  if (top.kind === "off" || top.kind === "error") return null;
  const funded = bounty.kind === "ready" ? bounty.data : [];
  return (
    <section className="mt-16 grid grid-cols-1 gap-12 lg:grid-cols-2">
      <div>
        <h2 className="font-display text-2xl font-bold">{copy.attention.title}</h2>
        <p className="mt-1 text-muted-foreground">{copy.attention.body}</p>
        <div className="mt-5">{top.kind === "ready" ? <RankedList rows={top.data} locale={locale} copy={copy} money={false} /> : <RankedLoading money={false} />}</div>
        <More to={localePath(locale, "/problems?sort=top")}>{copy.attention.all}</More>
      </div>
      <div>
        <h2 className="font-display text-2xl font-bold">{copy.prizes.title}</h2>
        <p className="mt-1 text-muted-foreground">{copy.prizes.body}</p>
        <div className="mt-5">
          {bounty.kind === "loading" ? (
            <RankedLoading money />
          ) : funded.length ? (
            <RankedList rows={funded} locale={locale} copy={copy} money />
          ) : (
            <p className="border-y border-line py-6 text-muted-foreground">{copy.prizes.empty}</p>
          )}
        </div>
        <div className="flex flex-wrap gap-x-6">
          <More to={localePath(locale, "/problems?sort=bounty")}>{copy.prizes.all}</More>
          <More to={localePath(locale, "/prizes")}>{copy.prizes.prizesLink}</More>
        </div>
      </div>
    </section>
  );
}

/** The top five by points, each with their profile and their GitHub. */
export function HomeLeaders({ copy, locale }: { copy: Copy; locale: Locale }) {
  const state = useLeaderboardPreview();
  if (state.kind === "off" || state.kind === "error") return null;
  const n = new Intl.NumberFormat(locale);
  const rows = state.kind === "ready" ? state.data : [];
  const c = copy.leaders;
  return (
    <section className="mt-16 rounded-xl border border-line bg-surface p-6 sm:p-8">
      <div className="grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.6fr)]">
        <div>
          <h2 className="font-display text-2xl font-bold">{c.title}</h2>
          <p className="mt-2 text-muted-foreground">{c.body}</p>
          <More to={localePath(locale, "/leaderboard")}>{c.all}</More>
        </div>
        {state.kind === "loading" ? (
          <LeadersLoading />
        ) : rows.length === 0 ? (
          <p className="text-muted-foreground">{c.empty}</p>
        ) : (
          <ol className="divide-y divide-line">
            {rows.map((row) => (
              <li key={row.githubId} className="flex items-center gap-4 py-3">
                <span className="w-6 text-end font-display text-lg font-bold text-muted-foreground tabular-nums">{row.rank}</span>
                <Avatar className="size-9">
                  <AvatarImage src={`https://github.com/${encodeURIComponent(row.handle)}.png?size=72`} alt="" />
                  <AvatarFallback>{row.handle.slice(0, 1).toUpperCase()}</AvatarFallback>
                </Avatar>
                <div className="min-w-0 flex-1">
                  <Link to={localePath(locale, `/u/${encodeURIComponent(row.handle)}`)} className="block truncate font-semibold hover:underline hover:underline-offset-4">
                    {row.handle}
                  </Link>
                  <p className="text-xs text-muted-foreground">{say(c.proved, { proved: row.proved })}</p>
                </div>
                <span className="text-sm font-semibold whitespace-nowrap tabular-nums">{say(c.points, { points: n.format(row.points ?? 0) })}</span>
                <a
                  {...newTab}
                  href={`https://github.com/${encodeURIComponent(row.handle)}`}
                  aria-label={say(c.github, { handle: row.handle })}
                  title={say(c.github, { handle: row.handle })}
                  className="grid size-10 place-items-center rounded-md text-muted-foreground hover:bg-band hover:text-ink"
                >
                  <GitHubIcon className="size-4" />
                </a>
              </li>
            ))}
          </ol>
        )}
      </div>
    </section>
  );
}
