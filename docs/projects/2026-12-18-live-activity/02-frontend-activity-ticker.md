# 02: Frontend: the activity strip

Repository: this one (`problems-of-life`), folder `web/`. Run every `npm`/`npx` command from `web/`.
Read `CLAUDE.md` at the repo root and `skills/maintainers/add-a-module/SKILL.md` first.

**Start only after the backend PR (`01-backend-activity-feed.md`) exists**, because you copy its schema. The
site must not be deployed before the API is (see `04-release-and-checklist.md`).

## 0. Branch

```sh
cd /Users/cyrus/Desktop/Code/problems-of-life
git fetch origin && git switch main && git pull --ff-only
git switch -c feat/activity-strip
```

## 1. What it looks like

```
┌──────────────────────────────── header (sticky, unchanged) ────────────────────────────────┐
│ Problems of Life     Submit  Formalize  Problems  Leaderboard  Sponsor        [search] [me] │
├─────────────────────────────────────────────────────────────────────────────────────────────┤
│ ● Live │ (o) @ravi proved Kepler's third law · first proof · 2 min ago   (o) @ana propo… │ ⏸ │
├─────────────────────────────────────────────────────────────────────────────────────────────┤
│ title sponsor line (presenter, unchanged)                                                     │
│ page …                                                                                        │
```

- One row, 36px tall (`h-9`), full width, a bottom border (`border-b border-line`), the content inside the
  same 1080px column as the page (`mx-auto max-w-site px-5 sm:px-8`).
- Left: a small dot and the word "Live" (the dot is never the only signal; the word is there).
- Middle: the items, scrolling right to left at about 40px a second, faded at both edges.
- Right: a pause/play button (icon only, with a label for screen readers).
- It is **not** sticky: it scrolls away under the sticky header.
- Not shown on `/login` and `/welcome`. Shown everywhere else, including the 404 page.

## 2. Files

```
web/graphql/schema/activity.graphqls                 copy of the backend's file (step 3)
web/graphql/schema/schema.graphqls                   copy of the backend's file (step 3)
web/src/modules/activity/
├── graphql/activity.graphql                         the query
├── components/ActivityTicker.tsx                    the strip
├── components/ActivityTicker.test.tsx
├── components/ActivityItem.tsx                      one item (avatar, words, links, time)
├── lib/describe.ts                                  item -> sentence parts (no JSX)
├── lib/describe.test.ts
├── lib/relative-time.ts                             "2 min ago"
├── lib/relative-time.test.ts
├── lib/use-reduced-motion.ts
├── lib/use-now.ts                                   a clock that ticks every 30 s
└── index.ts                                         export { ActivityTicker } only
web/src/shared/layout/SiteFrame.tsx                  a new `ticker` slot
web/src/routes/HeaderControls.tsx                    passes the ticker
web/src/routes/RouteLoading.tsx                      reserves the strip's 36px
web/src/globals.css                                  the marquee keyframes
web/src/shared/i18n/dictionaries/en.json             the "activity" strings
docs/projects/2026-12-18-live-activity/notes.md      a dated entry when done
```

## 3. Schema and query

1. Copy the backend's schema files into `web/graphql/schema/` (the whole folder must match, `npm run check`
   compares it when it can find the backend):
   ```sh
   cp ../../pol-golang-backend-activity/internal/graphql/schema/*.graphqls graphql/schema/
   ```
   (Adjust the path to wherever the backend branch is checked out.)
2. `web/src/modules/activity/graphql/activity.graphql`:
   ```graphql
   # The latest public events for the strip under the header (GET /api/activity).
   query Activity($limit: Int) {
     activity(limit: $limit) {
       generatedAt
       items {
         id
         kind
         at
         actor { handle avatarUrl }
         subject { kind id title }
         count
         countAtLeast
         firstProof
         byPipeline
         amountCents
       }
     }
   }
   ```
3. `npm run codegen`. It writes `ActivityDocument` and the `ActivityQuery` type into
   `src/shared/graphql/generated/operations.ts` and a new id into `persisted-queries.json`. Commit both.

## 4. Strings (`en.json`)

Add a top-level `"activity"` object. Keep the existing order style of the file (put it after `"queue"`).
`{actor}` and `{subject}` are filled with links, `{count}` with a number, `{amount}` with money.

```json
"activity": {
  "label": "Live activity",
  "live": "Live",
  "pause": "Pause live activity",
  "play": "Play live activity",
  "empty": "Nothing yet. Proofs, proposals and new problems will show here.",
  "kinds": {
    "proposed": { "one": "{actor} proposed {subject}", "other": "{actor} proposed {count} problems, latest {subject}" },
    "proposedAtLeast": "{actor} proposed {count}+ problems, latest {subject}",
    "formalized": { "one": "{actor} stated {subject} in totum", "other": "{actor} stated {count} problems in totum, latest {subject}" },
    "formalizedAtLeast": "{actor} stated {count}+ problems in totum, latest {subject}",
    "formalizedByPipeline": { "one": "{subject} was stated in totum by the pipeline", "other": "The pipeline stated {count} problems in totum, latest {subject}" },
    "formalizedByPipelineAtLeast": "The pipeline stated {count}+ problems in totum, latest {subject}",
    "proved": { "one": "{actor} proved {subject}", "other": "{actor} proved {count} problems, latest {subject}" },
    "provedAtLeast": "{actor} proved {count}+ problems, latest {subject}",
    "firstProof": "first proof",
    "funded": "{actor} added {amount} to the bounty on {subject}",
    "sponsored": "{subject} became a sponsor"
  }
}
```

Copy rules (they are checked in review): "proved", never "solved". No exclamation marks. A count that ran past
what the server read says `+` and never a made-up number.

Run `npm run check`: it validates plural forms.

## 5. `lib/describe.ts`

No JSX. Turns an item into a template and its values, so the component and the tests share one rule.

```ts
import type { ActivityQuery } from "@/shared/graphql";            // generated by codegen as <QueryName>Query
import type { Dictionary } from "@/shared/i18n/dictionaries";
import { plural, type Locale } from "@/shared/i18n";

export type ActivityItemData = NonNullable<ActivityQuery["activity"]>["items"][number];

export interface Described {
  /** The sentence with {actor}, {subject}, {count}, {amount} still in it. */
  template: string;
  /** Show the "first proof" tag. */
  firstProof: boolean;
  /** Where the subject links to, without the locale (call localePath on it). */
  subjectPath: string;
}

export function describe(item: ActivityItemData, copy: Dictionary["activity"]["kinds"], locale: Locale): Described
```

Rules:

- Pick the template from `kind`, `byPipeline`, `count`, `countAtLeast`:
  - `countAtLeast` true → the `…AtLeast` string.
  - else `plural(locale, copy.<kind>, item.count)` for `proposed`, `formalized`, `formalizedByPipeline`, `proved`.
  - `funded` and `sponsored` have one string (they are never grouped).
- `subjectPath`: `problem` → `/problems/<id>`; `proposal` → `/problems/proposed/<id>`; `sponsor` → `/sponsor`.
- An unknown `kind` (a newer server) returns `null`; the strip skips that item. Make the return type
  `Described | null`.

Also export `fill(template, values: Record<string, ReactNode>): ReactNode[]` from a small `lib/fill.ts`: split
the template on `/(\{\w+\})/`, replace each `{name}` with `values[name]` (a string or a link), keep the rest as
text. Give each piece a `key`. (There is a string-only `say()` in `modules/landing/components/HomeLive.tsx`;
it cannot put links in, so this one is new.)

Money: `formatCents(cents, locale)` from `@/shared/api/money` (the site's one money formatter).

### Tests (`describe.test.ts`)

One case per row: proposed ×1, proposed ×7, proposed 200+ (`countAtLeast`), formalized by a person, by the
pipeline ×1 and ×3, proved, proved first proof (tag true), funded (amount), sponsored, subject paths for
problem/proposal/sponsor, unknown kind → null. Also `fill` with two links and plain text around them.

## 6. `lib/relative-time.ts`, `lib/use-now.ts`, `lib/use-reduced-motion.ts`

- `ago(at: string, now: number, locale: string): string`: like `waited()` in
  `modules/queue/lib/pipelines.ts:68` (copy it; modules do not import each other's internals) but with
  `{ numeric: "auto", style: "short" }` and seconds under a minute shown as "now" (`format(0, "second")`).
  Test: 10 s → "now", 90 s → "1 min. ago" (whatever `Intl` gives for `en`; assert with `Intl` itself, not a literal),
  3 h, 2 days.
- `useNow(ms = 30_000): number`: `Date.now()` in state, updated by `setInterval`, cleared on unmount.
- `useReducedMotion(): boolean`: `matchMedia("(prefers-reduced-motion: reduce)")`, listening for `change`.
  `Typewriter.tsx:25` shows the check; tests stub `matchMedia` as `Typewriter.test.tsx:13` does.

## 7. `components/ActivityItem.tsx`

```tsx
<span className="inline-flex shrink-0 items-center gap-2 whitespace-nowrap text-sm">
  {avatar}                                      // <img src={avatarUrl} alt="" width={20} height={20} className="size-5 rounded-full" loading="lazy" />, or nothing
  <span>{fill(template, { actor, subject, count, amount })}</span>
  {firstProof && <Badge variant="outline" className="text-proved">{copy.firstProof}</Badge>}   // Badge from @/shared/design-system
  <time dateTime={item.at} className="text-muted-foreground">{ago(item.at, now, locale)}</time>
</span>
```

- `actor` = `<Link to={localePath(locale, "/u/" + handle)} tabIndex={tabbable ? 0 : -1} className="font-semibold hover:underline">@{handle}</Link>`
- `subject` = `<Link to={localePath(locale, subjectPath)} tabIndex={…} className="hover:underline">{title}</Link>`,
  title cut to 48 characters with `…` (`max-w-[24ch] truncate inline-block align-bottom` also works).
- Two links side by side, never one inside the other.
- Props: `item`, `copy` (`Dictionary["activity"]`), `locale`, `now`, `tabbable` (false for the hidden copy).
- Separate items with a `·` in `text-muted-foreground` and `aria-hidden`.

## 8. `components/ActivityTicker.tsx`

Props: `{ copy: Dictionary["activity"]; locale: Locale }`.

### 8.1 Data

```ts
const { pathname } = useLocation();
const hidden = pathname === "/login" || pathname === "/welcome";
const query = useQuery(ActivityDocument, hidden ? null : { limit: 20 }, { poll: 15_000, ttl: "max-age" });
const activity = fieldState(query, (data) => data.activity, "activity");
```

- `poll: 15_000` asks again every 15 s while the tab is visible and stops while it is hidden (built into
  `useQuery`). `ttl: "max-age"` follows the API's 10 s cache.
- `hidden` → render `null`. (Paths have no locale prefix; the locale is `?lang=`.)
- Save the last valid `ActivityFeed` whenever the field state is ready. An empty feed is valid. On an HTTP
  failure or an HTTP 200 with a null activity field and GraphQL errors, keep the last valid feed. A field
  error can replace the query's ready result, so handle it at the field level. Keep the saved feed scoped
  to this query and its variables.
- On an initial field or request error, including 503 `not_configured`, render `null`. While first loading,
  reserve 36px and show the "Live" label and one `Skeleton` bar (`h-3 w-64`).
- A valid feed with no items shows `copy.empty` in `text-muted-foreground` with no animation.
- In wave 1, move the query and last valid feed up to the common owner described in `03` §1.2.

### 8.2 Swapping in new data without a jump

Keep two pieces of state: `shown` (the items on screen) and `next` (the newest items from the server).

- First data: `shown = items`.
- Later data: compare the ordered item payloads with `shown`, including the IDs and all fields used for
  rendering, links and timestamps. If they match, clear `next`. Otherwise replace `next` with the latest
  items. An unchanged ID can still carry a new count, title, amount or timestamp.
- Apply `next` to `shown`:
  - in moving mode, on the track's `onAnimationIteration` event (the moment the loop starts again, so nothing
    jumps under the reader's eyes);
  - when paused by the button, or in reduced-motion mode, or in still mode (8.4), at once.

### 8.3 Moving mode (the marquee)

```tsx
<section aria-label={copy.label} className="activity-strip border-b border-line" data-paused={paused || undefined}>
  <div className="mx-auto flex h-9 max-w-site items-center gap-3 px-5 sm:px-8">
    <span className="flex shrink-0 items-center gap-1.5 text-xs font-semibold uppercase tracking-wide">
      <span aria-hidden className="activity-dot activity-dot-moving size-1.5 rounded-full bg-proved" />
      {copy.live}
    </span>
    <div ref={viewport} className="activity-viewport group relative min-w-0 flex-1 overflow-hidden">
      <div
        ref={track}
        className="activity-track flex w-max"
        style={{ "--activity-duration": `${seconds}s` } as React.CSSProperties}
        onAnimationIteration={applyNext}
      >
        <ul className="flex shrink-0 items-center gap-6 pe-6">{/* items, tabbable */}</ul>
        <ul aria-hidden className="flex shrink-0 items-center gap-6 pe-6">{/* same items, tabbable={false} */}</ul>
      </div>
    </div>
    <Button variant="ghost" size="icon" className="size-7 shrink-0"
            aria-label={paused ? copy.play : copy.pause} onClick={() => setPaused((p) => !p)}>
      {paused ? <Play /> : <Pause />}          {/* lucide-react icons, aria-hidden */}
    </Button>
  </div>
</section>
```

- Two identical lists side by side, each with the same end padding (`pe-6`) as its gap, so moving the track
  by exactly `-50%` lines the second copy up where the first started: a seamless loop.
- Speed: measure the first list's width with a `ResizeObserver`; `seconds = Math.max(20, width / 40)`.
- `globals.css` (next to the other keyframes, around line 186):
  ```css
  @keyframes activity-marquee {
    from { transform: translateX(0); }
    to { transform: translateX(-50%); }
  }
  .activity-track { animation: activity-marquee var(--activity-duration, 60s) linear infinite; }
  .activity-viewport:hover .activity-track,
  .activity-viewport:focus-within .activity-track,
  .activity-strip[data-paused] .activity-track,
  .activity-strip[data-paused] .activity-dot { animation-play-state: paused; }
  .activity-viewport {
    mask-image: linear-gradient(to right, transparent, black 2rem, black calc(100% - 2rem), transparent);
  }
  [dir="rtl"] .activity-track { animation-direction: reverse; }
  @keyframes activity-dot { 50% { opacity: 0.35; } }
  .activity-dot-moving { animation: activity-dot 2s ease-in-out infinite; }
  @media (prefers-reduced-motion: reduce) {
    .activity-track, .activity-dot { animation: none; }
  }
  ```
  The reduced-motion block matters: `globals.css:81` shortens every animation to 0.01ms, which would make an
  infinite marquee flicker. `animation: none` stops it.
- Hover and keyboard focus pause it (CSS above). The button pauses it for good (WCAG 2.2.2: anything that
  moves for more than five seconds needs a way to stop it). Keep `paused` in component state only.

### 8.4 Still mode (few items)

If the first list is narrower than the viewport, there is nothing to scroll: render one list, no second copy,
a static dot, and no pause button. The loading and empty states also use a static dot.

### 8.5 Reduced-motion mode

When `useReducedMotion()` is true: no track, no second copy. Show **one** item at a time and move to the next
every 6 s (`setInterval`), stopped while hovered, focused, or paused with the button (the button stays, since
the content still changes on its own). Wrap around at the end.

### 8.6 Accessibility

- `<section aria-label={copy.label}>`. **No `aria-live`**: a strip that changes every few seconds would talk
  over the page for screen-reader users.
- The hidden copy is `aria-hidden` and its links have `tabIndex={-1}`.
- Each time is a `<time dateTime>`.
- Text and links keep the page's contrast (`text-foreground`, `text-muted-foreground`). The dot is decoration.
- Touch targets: the pause button is `size-7` inside a 36px row; fine for a secondary control. Item links are
  inline text, as elsewhere on the site.

## 9. Placing it

1. `web/src/shared/layout/SiteFrame.tsx`: add a `ticker?: ReactNode` prop and render it between
   `<SiteHeader {...slots} />` and `{presenter}`. Update the doc comment ("header, the live activity strip, the
   title sponsor's line, …"). `shared/` does not import the module: the route passes it in.
2. `web/src/routes/HeaderControls.tsx`: import `ActivityTicker` from `@/modules/activity` and add
   `ticker: <ActivityTicker copy={dict.activity} locale={locale} />` to the returned object. Update its comment.
3. `web/src/routes/RouteLoading.tsx`: after the header-height bar, add a `h-9 border-b border-line` bar so the
   first paint already has the strip's space. Skip it on `/login` and `/welcome` (read
   `window.location.pathname`; this fallback renders before the router is ready).
4. `web/package.json` `sideEffects` does not change (nothing is imported only for its side effects).

## 10. Tests (`ActivityTicker.test.tsx`)

Use `fakeApi` with a `"GQL Activity"` route and `gql({ activity: … })`, `render(node, path)` and `settle()` from
`@/shared/testing/render`, as `AnswersLive.test.tsx` does. Stub `matchMedia` as `Typewriter.test.tsx` does.
jsdom has no layout: stub `ResizeObserver`, and make the width check take an injectable function or default to
moving mode when widths are 0, so tests can pick the mode.

Cases:

1. Renders items: "@ravi", the problem title, a link to `/problems/<id>`, a link to `/u/ravi`.
2. A first proof shows the "first proof" text.
3. A grouped item shows "proposed 7 problems, latest …"; `countAtLeast` shows "200+".
4. A pipeline formalization has no `@` link and says "by the pipeline".
5. A funded item shows the amount as money.
6. On `/login` and on `/welcome` nothing renders and no request is made.
7. A 503 `not_configured` renders nothing.
8. An error before any data renders nothing. After data, both an HTTP failure and HTTP 200 with
   `data.activity: null` and an error at `activity` keep the last valid feed. A later valid empty feed clears it.
9. Empty `items` shows `copy.empty`.
10. Loading shows the row (36px reserve) with a skeleton (`loadingView` helper).
11. Moving mode renders two lists; the second is `aria-hidden` and its links have `tabindex="-1"`.
12. The pause button's accessible label switches between the Pause and Play actions. The strip's
    `data-paused` stops both the track
    and the dot. Verify both animations' play states in a browser.
13. Reduced motion: one item at a time; after `vi.advanceTimersByTime(6000)` the next item shows; no second list.
14. New data while moving is not shown until an `animationiteration` event fires on the track; when paused it
    shows at once. If a poll queues B while A is shown and the following poll returns A, the next loop
    still shows A. A changed count or title under the same item ID updates at the loop point.
15. Polling: with fake timers, a second request is made after 15 s.
16. The section has `aria-label` and no `aria-live` anywhere inside it.

Add a SiteFrame/HeaderControls check that the strip sits after `<header>` and before the title sponsor line
(an existing layout test may already render `SiteFrame`; extend it).

## 11. Done means

From `web/`:

```sh
npx tsc -b && npx eslint . && npm run check && npm test && npm run build
```

Then look at it for real: `npm run dev` with the backend running on `:8080` (`make dev` in the backend
worktree; see `04-release-and-checklist.md`), and check:

- `/`, `/problems`, a problem page, `/leaderboard`, `/queue`, `/u/<handle>`, the 404 page: the strip is there,
  under the header, and scrolls away with the page.
- `/login`, `/welcome`: no strip.
- 390px, 768px, 1440px wide: no horizontal page overflow (`document.documentElement.scrollWidth === innerWidth`).
- Hover stops it; Tab into a link stops it; the button stops it and says "Play live activity".
- With "reduce motion" on in macOS settings (or Chrome devtools rendering emulation): no scrolling, one item
  at a time.
- Dark and light themes: text readable, dot visible.
- Switch tabs for a minute and come back: no requests while hidden (Network panel), one on return.

Add a dated entry to this project's `notes.md`. Open a **draft** PR titled
`feat(site): live activity strip under the header`. Do not merge.
