# GraphQL for the site's reads

## 2026-12-15

The site's public reads moved from REST to the server's `/api/graphql`, through one client in
`web/src/shared/graphql`.

- Each query is a `.graphql` file beside its module. `npm run codegen` (scripts/graphql-codegen.ts) checks
  each against a copy of the server's schema (`web/graphql/schema`), writes the types and
  `src/shared/graphql/generated/persisted-queries.json`, and the build writes it to
  `dist/graphql/persisted-queries.json`, which the server reads at start. `npm run check` fails on stale
  output or a schema that differs from the server's.
- The client sends `GET ?id=<sha256>` with sorted variables. In development a query the server does not
  know is sent again by POST with its text. Answers are shared while in flight and kept for a ttl, or for
  the answer's own max-age (`ttl: "max-age"`), stale while revalidate when asked.
- One query per page. A page's query primes its parts' small queries, so the parts ask nothing.
- The home page's parts read `shared/graphql/home.ts` (`getHomeStats`, `useTopProblems` and so on): one
  HomePage request between them, public max-age=30, prefetched on the home page's start and on hovering
  the logo.

Requests (public API, local production-mode run, persisted queries only):

| Page | Before (live) | After |
|---|---|---|
| `/` | 9 (about 391 KB raw) | HomePage + SponsorList (shared by every page, cached) |
| `/problems/{id}` | 8 (about 348 KB raw) | ProblemPage (36 KB raw on the bench seed) + SponsorList |
| `/problems` | 4 or more | ProblemsPage, plus RankedProblems only past 1000 rows |
| `/leaderboard` | several | LeaderboardPage (+ LeaderboardPodium when the podium has people) |
| `/bounties` | several | GrandBountiesPage |
| `/sponsor` | several | SponsorPage + SponsorTitleSlot (no-store on purpose) |

Still on REST: the session, votes of the signed-in person, wallets, payouts, checkouts, the account,
sending answers and problems, the community problem a person has pending, point notices, admin.

## 2026-12-16

The static site now has its own Nginx image and EKS release workflow. Browser
requests use the API origin. Nginx includes the API's live problem metadata
and passes through generated public documents and social cards. The API
loads persisted operations from its pinned repository snapshot.

## 2026-12-20

The live activity strip treats GraphQL field errors like request errors and
keeps the last feed after a later error. It applies queued updates when
scrolling pauses, skips unknown event kinds, and remeasures when its list
returns after a route or motion preference change. The loading row reserves
the same height as the strip.

## 2026-12-20 — Activity review follow-up

The home list filters unsupported events before taking five rows and shares the
ticker's polling schedule. The ticker resumes after focus leaves a removed row
and takes new items immediately when there is no track. The home statistics keep
the last live answer while refreshing an expired cache entry.

## 2026-12-20 — Activity keyboard and refresh fixes

The activity strip stops the marquee and reveals each link as it receives
focus. The home activity list and statistics keep their last successful
values when a later response contains a GraphQL field error.

The keyboard reveal leaves pointer activation on the moving strip intact.
The shared statistics cache keeps its last usable answer across remounts.
The reduced-motion strip can scroll manually when an item is wider than the viewport.
Only the moving marquee uses the edge fade, so stationary text stays visible.
