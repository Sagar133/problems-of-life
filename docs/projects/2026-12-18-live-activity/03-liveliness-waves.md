# 03: Part two: a site that feels alive

The strip (`01`, `02`) is the first and biggest piece. This file is the rest, in three waves. Each wave is its own
PR. Do them in order: wave 1 needs the strip, wave 3 needs backend work.

## What "alive" means here, and what it does not

Alive means the page shows that things are happening and changes when they do:

- real events, with real times ("2 min ago"), that keep updating while the page is open;
- numbers that move when, and only when, the real number moved;
- new rows that are marked as new for a moment.

It does not mean decoration. **Never**: confetti, bouncing, fake counters, numbers that count up from zero on
every visit, "🔥", exclamation marks, "trending" claims without a window, or any count of users or agents the
site did not measure. A number on screen always has its source or its window next to it ("this week",
"in the queue now").

Every piece:

- respects `prefers-reduced-motion` (no movement; show the change as text instead, such as a "New" badge);
- never makes colour the only signal;
- polls with `useQuery(..., { poll })`, which stops while the tab is hidden;
- takes strings from `en.json` and colours from tokens;
- has tests with `fakeApi`, and passes the done-list in `CLAUDE.md`.

## Wave 1: reuse the feed (frontend only)

Branch `feat/site-alive-wave-1`, after the strip is merged.

### 1.1 Shared time helpers

Move `ago()` and `useNow()` from `web/src/modules/activity/lib/` to `web/src/shared/time/` (`relative-time.ts`,
`use-now.ts`, an `index.ts`), with their tests. Update the activity module to import from `@/shared/time`.
Then make the two other "x ago" places tick: `modules/queue/lib/pipelines.ts` (`waited`) and
`modules/proposals/lib/top-submitters.ts` each format a time from a `now` they are given; pass them
`useNow()`'s value from their component so the words update every 30 s. Do not change their wording.

### 1.2 "Latest" on the home page

- New component `ActivityList` in `modules/activity/components/`, exported from the module's `index.ts`. It shows
  the newest five items as a vertical list (`divide-y divide-line border-y border-line`, one `ActivityItem` per
  row, time on the right).
- Export an `ActivityFeedProvider` and consumer hook from the activity module. Mount the provider in
  `routes/LangLayout.tsx` around `SiteFrame` and its outlet. Also wrap the standalone `SiteFrame` in
  `routes/GlobalNotFound.tsx` with the provider inside its `LocaleProvider`. On either route it owns the single
  `useQuery(ActivityDocument, { limit: 20 }, { poll: 15_000, ttl: "max-age" })` call and the field handling
  from `02` §8.1. Pass null variables and hide the feed on `/login` and `/welcome`. The strip and list use
  the provider's result; the list takes the first five items. Mounting the list starts no request or timer.
  Test that an unmatched URL shows the strip and starts one Activity polling schedule.
- New rows slide in? No: new rows get the "new for a moment" treatment from 2.1 (a background that fades out
  over 3 s; under reduced motion a "New" text badge for 10 s instead).
- Place it in `modules/landing/components/HomeLive.tsx` after the numbers section, with an `h2` from
  `en.json` ("Latest", sentence case) and a link "Pipeline queue" to `/queue`. The landing module takes the
  component as a prop from `routes/LandingPage.tsx` (a module never imports another module; the route composes).
- Loading: five skeleton rows shaped like the real ones (`RankedLoading` in `HomeLive.tsx` is the pattern).
  Off or error: the section hides itself, as the other home sections do.
- Tests: five rows from twenty items, hides on an initial 503, and a new item gets the "new" marker.
  Mount the list after the strip and count requests to verify one initial Activity request and one per
  polling interval, even if the consumers mount at different times.

### 1.3 Numbers that move only when they change

- New `AnimatedNumber` in `web/src/shared/design-system/components/`, exported from the design system's
  `index.ts`. Props: `value: number`, `format: (n: number) => string`.
- First render: show `format(value)` at once. **Never count up from zero.**
- When `value` changes: tween from the old value to the new one over 600 ms with `requestAnimationFrame`
  (ease-out), then a brief `text-proved` colour that fades back over 1 s. Reduced motion: jump straight to the
  new value, no colour.
- `aria-live` stays off. Render the final value in a visually hidden span so screen readers read one number,
  not the frames: `<span aria-hidden>{shown}</span><span className="sr-only">{format(value)}</span>`.
- Use it for the home page numbers (`stats` in the `HomePage` query: problems, proposed problems, solvers,
  answers, bounty money). Today they come once from `useHomeStats()` in `shared/graphql/home.ts`, which reads
  the one big `HomePage` query (it includes up to 1000 catalog rows). **Do not poll that query.** Add a small
  query `modules/landing/graphql/home-stats.graphql`:
  `query HomeStats { stats { problems proposedProblems solvers answers bountyCents } }`, run `npm run codegen`,
  and show `useHomeStats()` first. When it returns valid stats, prime `HomeStatsDocument` with those
  stats and a 60 s TTL if there is no fresh cached answer. Enable the small query only after the cache is
  ready. Its immediate `useQuery` read then uses the cache. The first scheduled network poll is 60 s later
  while visible, with the usual refresh when the tab comes back into view. Keep the HomePage stats on
  screen until valid polled stats arrive.
- Tests: no animation on first render; on change, after `vi.advanceTimersByTime(600)` the new value shows;
  reduced motion shows the new value at once. On a fresh load in a visible tab, assert that HomePage
  supplies the numbers, that there is no HomeStats request on mount, and that the first HomeStats request
  happens at the scheduled poll.

### 1.4 The strip's dot and "Live" label

Already done in `02`. Nothing more: one moving element per screen is enough.

## Wave 2: mark what is new (frontend only)

Branch `feat/site-alive-wave-2`.

### 2.1 A shared "arrived since you opened the page" hook

`web/src/shared/time/use-arrivals.ts`:

```ts
/** Ids that were not in the first list this component saw. Each stays "new" for `ms`, then drops out. */
export function useArrivals(ids: readonly string[] | null, ms = 3_000): ReadonlySet<string>
```

- The first non-null list is the baseline: nothing in it is ever "new" (so opening a page marks nothing).
- An id that appears later is new for `ms`, then removed (one `setTimeout` per batch; clear on unmount).
- Tests with fake timers: baseline marks nothing; a new id is new, then not after `ms`; a removed then re-added
  id counts as new again.

And a CSS class in `globals.css`:

```css
@keyframes arrived { from { background-color: var(--proved-soft); } to { background-color: transparent; } }
.arrived { animation: arrived 3s ease-out; }
@media (prefers-reduced-motion: reduce) { .arrived { animation: none; } }
```

Under reduced motion, rows in the set also show a small "New" text badge (from `en.json`) so the change is
still visible. That rule makes the badge the signal everywhere; the colour is extra.

### 2.2 Problem page: answers as they come

- `modules/answers/components/AnswersLive.tsx` already polls every 30 s. Pass its row keys (`seq`) through
  `useArrivals` and add `arrived` (plus the badge under reduced motion) to new rows.
- When the problem's `firstProof` goes from null to set **during the visit**, show one line above the table:
  "Proved just now by @handle. The answer was checked by totum." (`role="status"`, so it is read once). It
  stays until the page is left. Do not show it on load for a problem proved earlier: the page already says so.
- Tests: a poll that adds a row marks it; a poll that adds the first proof shows the line once; a page opened
  on a proved problem shows no line.

### 2.3 Queue page

- `modules/queue/components/Queue.tsx` refreshes every 30 s (`refreshMs`). Use `useArrivals` on item ids, and
  mark rows whose stage changed since the last refresh the same way (keep the last `id → stage` map in a ref).
- Tests: a new item and a stage change are marked; nothing on first load.

### 2.4 Leaderboard

- Find the leaderboard list that polls (`modules/answers/components/LeaderboardLive.tsx` and/or
  `modules/leaderboard/components/Leaderboard.tsx`; read both). If it does not poll, add `poll: 60_000`.
- Rows whose points changed since the last answer get `arrived`, and the points use `AnimatedNumber`.
- Do not reorder with animation in this wave; rows move to their new place at once.

### 2.5 Problems table: "New this week"

- Check `web/graphql/schema/catalog.graphqls` for a creation time on the rows the problems table reads
  (`problemTable` / its row type). If there is one, show a "New this week" text badge (`Badge variant="outline"`)
  on problems created in the last 7 days. The label says its window, by the house rule.
- **If the row type has no creation time, stop this item** and add a line to `notes.md`: "2.5 needs
  `createdAt` on the problem table rows (backend)". Do not add backend fields in a frontend PR.

## Wave 3: needs backend fields

Each item is a backend PR first (same release order as `04`), then a frontend PR. Read `01` for how a field is
added (schema file, `gqlgen.yml`, resolver, `make graphql`, `TestEveryRESTKeyIsInTheSchema`, `docs/api.md`, tests).

### 3.1 "N in the queue now" in the strip

- Backend: add `waiting: ActivityWaiting!` to `ActivityFeed`, with `proposals`, `formalizations`, `answers`
  (`Int!` each): how many items are in flight now. Take them from `internal/queue` (the public queue already
  counts items by kind in `queue.Page.Counts`; call the queue service once (any limit; only `Counts` and `Truncated` are used),
  do not write a second query that could disagree). Add `waitingAtLeast: Boolean!` from `queue.Page.Truncated`
  (the counts are then a floor: show "200+"). Computed in the same 10 s cached load. Test: the numbers equal
  what `GET /api/queue` reports for the same data. Give `activity.New` the `*queue.Service` as a third argument.
- Frontend: after "Live" in the strip, a link "12 in the queue" (plural forms in `en.json`) to `/queue`,
  the number through `AnimatedNumber`. Hidden below 640px (`hidden sm:inline`) so the strip stays one line.
- Not in the header: a sixth header item overflowed at 768–900px in the 2026-12-17 audit.

### 3.2 Leaderboard rank movement (decide before building)

Showing "▲ 3" next to a rank needs yesterday's ranks, which nothing stores today. It would need a daily snapshot
(a small collection written once a day, by the API at its first request after midnight UTC or by a worker), a
field `rankChange(since: "1d")` on leaderboard rows, and a choice of what "since" means. Write this up as a
proposal for a person to approve before any code. With the arrows: text "up 3 since yesterday" for screen
readers, and an animated reorder (FLIP: measure, move, transition `transform`; none under reduced motion).

### 3.3 Profile activity grid

- Backend: `user(handle)` gains `activityDays: [ProfileActivityDay!]` (`day: String!` as `YYYY-MM-DD` UTC,
  `count: Int!`) for the last 26 weeks: proved answers, approved proposals and approved formalizations by that
  account's `githubId`, using the same privacy rules as the feed (`01`, 2.1). One aggregation per source with
  `$group` by day; cached with the profile.
- Frontend: a 26×7 grid of small squares on the profile, five shades from tokens (add `--activity-0..4` to
  `tokens.css` for every theme), each square with a `title` and the whole grid with a text summary
  ("142 contributions in the last 26 weeks") so colour is not the only signal. No animation.

## Order and size

| Wave | PRs | Backend | Rough size |
|---|---|---|---|
| Strip (`01`, `02`) | 2 | yes | largest |
| 1 | 1 | no | medium |
| 2 | 1 | no | medium |
| 3.1 | 2 | yes | small |
| 3.2 | proposal first | yes | large |
| 3.3 | 2 | yes | medium |
