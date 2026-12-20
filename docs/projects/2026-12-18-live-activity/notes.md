# Live activity

A strip under the header that shows what people are doing on the site, and a set of smaller changes that
make the rest of the site feel alive. It needs work in both repositories: the API
(`tinyhumansai/pol-golang-backend`, Go) and this site (`web/`).

These docs are written to be carried out step by step by a coding model. Read them in this order:

| File | What it covers | Repository |
|---|---|---|
| `notes.md` (this file) | Goal, decisions, rules, the order of work | both |
| `01-backend-activity-feed.md` | `GET /api/activity` and the GraphQL `activity` field | pol-golang-backend |
| `02-frontend-activity-ticker.md` | The `ActivityTicker` strip and where it sits | problems-of-life (`web/`) |
| `03-liveliness-waves.md` | Part two: the rest of the site, in three waves | problems-of-life, some backend |
| `04-release-and-checklist.md` | Toolchain set-up, checks, PRs, release order, acceptance list | both |

## The goal

People see work happening as it happens: "@ravi proved Kepler's third law", "@ana proposed a problem", "Saturn's
rings is open for answers". Visitors see the site is in use; contributors see their own work show up.

## Decisions (made with the person who asked, 2026-12-18)

1. **Failed answers stay out.** Only answers that proved show up. `not_proved` and errors never appear.
2. **Every page except sign-in and welcome** shows the strip: `/login` and `/welcome` hide it.
3. **Bursts are grouped, not hidden.** One account sending 40 proposals in ten minutes shows as one item:
   "@senamakel proposed 40 problems", with the newest title. (In the 30 days to 2026-12-18 one account sent about
   60% of all activity, so without grouping the strip would show one name.)
4. **The strip scrolls away with the page.** It is not sticky.

## What exists today (checked 2026-12-18 on `origin/main` of both repos)

- There is no activity feed, no websocket, no server-sent events and no change streams anywhere. Everything
  live on the site is polling: `useQuery(..., { poll: ms })` in `web/src/shared/graphql/use-query.ts`
  already asks again every `poll` ms while the tab is in view and stops while it is hidden.
- The public queue (`internal/queue`, `GET /api/queue`, the `/queue` page) lists items still in a pipeline,
  not things that finished. `highlights` lists the latest 20 first proofs. Neither is a feed.
- Cloudflare caches persisted GraphQL `GET`s for as long as the API's `Cache-Control` says. The API runs 2 to 6
  replicas. Polling every 15 seconds behind a 10 second cache costs the database almost nothing.

## The shape of the solution

```
MongoDB ──(5 small sorted reads, every 10 s per replica)──► internal/activity.Service
   proposals (approved)          │  merge, newest first
   formalizations (approved)     │  drop anything private
   submissions (proved)          │  group bursts (same person, same kind, 30 min)
   bounties (funded)             │  keep the newest N
   sponsors (active)             ▼
                       GET /api/activity      GraphQL: activity(limit)
                                                   │ persisted GET ?id=, Cache-Control max-age=10
                                                   ▼
                        web: modules/activity  ─ ActivityTicker (polls 15 s, scrolls, pauses)
                                                   │
                        SiteFrame slot "ticker", directly under SiteHeader, every page but /login, /welcome
```

## Rules that apply to every step

- **Words.** "proved", never "solved". "Cure" and "solve" name goals, never results. A refutation is the same
  size as a proof. No exclamation marks, no hype, no confetti. Read `docs/brand/2026-12-11-approved-claims.md`.
- **Numbers carry their source or window.** Never show a count of users or agents the site did not measure.
- **Privacy.** The feed shows only what is already public elsewhere on the site: handles, problem titles,
  bounty funders' handles and amounts, sponsor names. Never emails, answer files, logs, failed answers,
  pending or rejected proposals, withheld proposals, drafts, or payouts.
- **Strings** go in `web/src/shared/i18n/dictionaries/en.json`. **Colours** come from tokens. **UI parts** come
  from `@/shared/design-system`.
- **Motion** respects `prefers-reduced-motion`. Anything that moves on its own for more than five seconds
  has a visible pause control (WCAG 2.2.2).
- **Never push or merge without a person saying so.** Open PRs as drafts and stop.

## Out of scope

Websockets or server-sent events (polling behind the CDN is enough at this size), notifications, email,
a separate activity page (the `/queue` page is the full list), and personal feeds.

## Status

- 2026-12-18: research done on both repos; plan and these docs written (`docs/live-activity-plan`).
- 2026-12-18: the strip is built, in two repos, on local branches only (nothing pushed, no PR, nothing deployed).
  - Backend, `pol-golang-backend` worktree `../pol-golang-backend-activity`, branch `feat/activity-feed`:
    `internal/activity` (feed, grouping, privacy filters, 10 s cache), `GET /api/activity`, GraphQL `activity(limit)`,
    two indexes (`bounties.by_status_funded`, `formalizations.by_status_published`), a `docs/api.md` section, tests.
    `make check` passed (gofmt, vet, every test with MongoDB and Moto). The worktree's
    `third_party/problems-of-life` submodule had to be initialised: several tests read its data.
  - Site, branch `feat/activity-strip`: `modules/activity` (query, describe, fill, relative time, motion hooks,
    `ActivityTicker`, `ActivityItem`), a `ticker` slot in `SiteFrame`, the marquee CSS, the loading row's 36px,
    `en.json` strings, the schema copy and codegen. `tsc`, `eslint`, `npm run check`, `npm test` (514 passed) and
    `npm run build` pass. Checked in Chromium with sample data: it moves at 1440 and 390 wide, no overflow, has a
    pause button, shows one item at a time under reduced motion, and is hidden on `/login`.
  - Not done: part two (`03-liveliness-waves.md`) and the home page's `ActivityList`.
  - Deviation from `01`: a formalization's event time is `publishedAt` (the doc said `reviewedAt`), since the
    feed says "stated in totum".
  - Release order (`04` §4) is still for a person: API first, then the site, then the gitlink bump.
- 2026-12-18 (later): everything in the plan is built and up as draft PRs. Nothing is merged or deployed.

  | Order | PR | Branch | What |
  |---|---|---|---|
  | 1 | pol-golang-backend #82 | `feat/activity-feed` | The feed: `GET /api/activity`, GraphQL `activity` |
  | 2 | pol-golang-backend #85 (on #82) | `feat/liveliness-fields` | `ActivityFeed.waiting`, `LeaderboardRow.rankChange`, `Profile.activityDays` |
  | 3 | problems-of-life #126 | `feat/activity-strip` | The strip under the header |
  | 4 | problems-of-life #128 (on #126) | `feat/site-alive-wave-1` | Home "Latest", live numbers, ticking times |
  | 5 | problems-of-life #129 (on #128) | `feat/site-alive-wave-2` | New and changed rows marked: answers, queue, leaderboard; "New this week" |
  | 6 | problems-of-life #130 (on #129) | `feat/site-alive-wave-3` | Queue count in the strip, rank moves, profile activity grid |
  | 7 | backend gitlink PR | — | Pin the site SHA containing the strip and all waves, then deploy and verify the API |
  | 8 | deploy-site | — | Approve the held run for the verified site SHA |
  | — | this PR, #127 | `docs/live-activity-plan` | These docs |

  - Hold site production deployments before #126 merges. Deploy and verify the API with both backend PRs
    and the final site manifest before approving the site run (`04` §4).
  - 3.2 (rank moves) was "decide before building". It is built in its smallest form so it can be judged
    working: a snapshot from the first leaderboard read of each UTC day, top 1,000 ranks, kept 8 days
    (`leaderboard_snapshots`). Dropping it means dropping that part of #85 and the arrow in #130.
  - 2.5 did not need the backend: the problems table rows already carry `createdAt`.
  - `demo/live-activity-all` in both repos holds everything merged, for a look end to end. It is not for merging.

- 2026-12-20: PR #127 review clarified the production hold, persisted-query verification and rollback for all three waves.
- 2026-12-20: The backend plan now specifies event-time reads and applies privacy checks before the public-event limit. The reviewed #82 diff still cuts proposal candidates by creation time, so apply these corrections in the backend before release.
- 2026-12-20: The site plan now retains the last valid feed on GraphQL field errors, pauses both strip animations, shares one Activity polling owner, and specifies the HomeStats cache prime already present in the site stack.
- 2026-12-20: PR #127 review clarified ticker updates and the pause label, added the standalone 404 to the shared feed plan, and aligned the release checklist with the deployment workflow and backend limits.
