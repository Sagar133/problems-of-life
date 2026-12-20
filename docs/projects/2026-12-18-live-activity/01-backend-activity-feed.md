# 01: Backend: the activity feed

Repository: `tinyhumansai/pol-golang-backend` (local clone: `/Users/cyrus/Desktop/Code/pol-golang-backend`).
Read `AGENTS.md` there first; its rules win over anything here.

Every file path and line number below was checked on `origin/main` at `75eaa0c` (2026-12-18). If a line
number has moved, search for the quoted code instead.

## 0. Before you start

1. The local clone's working tree is on someone else's branch (`fix/community-problems-paging`). **Do not touch
   it.** Make a separate worktree from `origin/main`:
   ```sh
   cd /Users/cyrus/Desktop/Code/pol-golang-backend
   git fetch origin
   git worktree add ../pol-golang-backend-activity -b feat/activity-feed origin/main
   cd ../pol-golang-backend-activity
   ```
   Do all backend work in `../pol-golang-backend-activity`.
2. Toolchain: see `04-release-and-checklist.md`, section 1 (Go and Docker are not installed on this Mac yet).

## 1. What to build

- A new package `internal/activity` with a `Service` that returns the latest public events, newest first.
- `GET /api/activity?limit=20`: no sign-in, `Cache-Control: public, max-age=10`.
- GraphQL field `activity(limit: Int): ActivityFeed`, same data, same cache.
- MongoDB indexes for proposal review time, formalization publication time and bounty funding time.
- Tests for every privacy rule, the grouping, the route and the schema.
- A section in `docs/api.md`.

## 2. The events

There are five kinds. Read each source in descending event-time order. Use `_id` ascending to break ties within each read.

| `kind` | Means | Collection and filter | Sort (index) | Event time | Actor | Subject |
|---|---|---|---|---|---|---|
| `proposed` | A problem proposal was approved | `proposals`: `status: "approved"` | `reviewedAt: -1` for reviewed proposals and `createdAt: -1` for the fallback stream (new indexes, §6.1) | `reviewedAt`, else `createdAt` | `handle`, `githubId` | the problem if `catalog.GetPublished(id)` finds it, else the proposal |
| `formalized` | A formalization was published and its problem is public | `formalizations`: `status: "approved"`, `publishedAt` set | `publishedAt: -1` (`by_status_published`) | `publishedAt` | `handle`, `githubId`; **none** when `draftedBy == "pipeline"` or `handle == "auto:pipeline"` (then `byPipeline: true`) | the problem (`problemId`) |
| `proved` | An answer proved its problem | `submissions`: `status: "proved"`, `kind: "problem"` | `verdict.judgedAt: -1` (`by_status_judged`) | `verdict.judgedAt` | `handle`, `githubId` | the problem (`problem`) |
| `funded` | Someone added money to a problem's bounty | `bounties`: `status: "funded"` | `fundedAt: -1` (**new index** `by_status_funded`) | `fundedAt` | `handle`, `githubId` | the problem, or the proposal when `problemId` is a `c-…` id not in the catalog |
| `sponsored` | A sponsor started | `sponsors`: `status` in `["active", "past_due"]` | `activatedAt: -1` (no index; the collection has a handful of rows) | `activatedAt` | none | `{kind: "sponsor", title: <sponsor.name>}` |

How to reach each collection (`db` is `*store.Store`):
`db.Proposals()`, `db.Formalizations()`, `db.Submissions` (a field, not a method),
`db.DB.Collection(store.CollBounties)`, `db.DB.Collection(store.CollSponsors)`. Withheld checks use
`store.ScreenBlock` inside `Proposal.Withheld()`; call the method, do not reimplement it.

Constants already in the code (use them, do not retype strings):
`store.ProposalApproved`, `store.StatusProved`, `store.KindProblem`, `store.BountyFunded`,
`store.SponsorActive`, `store.SponsorPastDue`, `store.DraftedByPipeline`, `store.LegacyPipelineHandle`,
`store.CreditFirstProof`. The formalization status `"approved"` is an unexported constant in
`internal/proposals/formalizations.go` (`formalizationApproved`); use `store.ProposalApproved`, which is the same
string `"approved"` (`store.PublishedFormalizationFilter()` in `internal/store/docs_scoring.go` does exactly this).

### 2.1 Privacy rules (each one needs a test, section 7)

Drop an event when any of these is true:

1. A proposal is not `approved` (pending and rejected never show).
2. A proposal is withheld: `store.Proposal.Withheld()` returns true (`internal/store/docs_growth.go:90`). Apply it
   to `proposed` events and to `funded` events whose subject is a proposal.
3. An answer is not `proved` (`not_proved`, `error`, `pending`, `claimed` never show).
4. An answer is a pipeline test (`kind != "problem"`).
5. The problem is not public: `catalog.GetPublished(problemID)` returns false (archived, or not in the catalog).
   Applies to `formalized`, `proved`, and `funded` on a problem. (For `proposed`, a proposal not yet in the
   catalog is fine: link to the proposal page.)
6. A formalization is not `approved` (drafts, queued, invalid, checked, rejected never show).
7. A bounty is not `funded`; a sponsor is not `active` or `past_due`.

Never put these in the output, even if they are in the document you read: email, `nonce`, file keys, logs,
`sigDigest`, `stripeSessionId`, `stripeSubscriptionId`, the raw `_id` of a submission, bounty or sponsor (use the
hashed id, section 3), the sponsor's `handle` or `githubId`, or any `screening` data. Use a projection on
every `Find`. Proposal reads for `proposed` and `funded` must include the screening fields that
`Proposal.Withheld()` checks. Keep them inside the privacy filter and exclude them from the public event.
Read source `_id` values internally to generate the public IDs.

### 2.2 The first-proof tag

A `proved` event has `firstProof: true` when `credit.kind == store.CreditFirstProof` **and**
`credit.provisional == false`. Otherwise false. A first proof is never grouped (section 4).

Do not drop `also_proved` or `duplicate_proof` answers: they still proved. Grouping keeps them from flooding.

## 3. The output shape

File `internal/activity/activity.go`. JSON tags are the API's keys; GraphQL binds to these structs.

```go
package activity

// Feed answers GET /api/activity: the latest public events on the site, newest first.
type Feed struct {
	Items       []Item `json:"items"`
	GeneratedAt string `json:"generatedAt"` // ISO 8601 with milliseconds, UTC
}

// Item is one event, or a burst of the same kind by the same account (Count > 1).
type Item struct {
	ID          string   `json:"id"`          // stable: kind + ":" + 16 hex of sha256(collection + ":" + _id of the newest event)
	Kind        string   `json:"kind"`        // proposed | formalized | proved | funded | sponsored
	At          string   `json:"at"`          // ISO 8601 with milliseconds, UTC: the newest event's time
	Actor       *Actor   `json:"actor"`       // nil for sponsored, and for byPipeline
	Subject     Subject  `json:"subject"`     // the newest event's subject
	Count       int      `json:"count"`       // 1, or how many events this burst holds
	CountAtLeast bool    `json:"countAtLeast"` // true when the burst ran past what was read: show "40+"
	FirstProof  bool     `json:"firstProof"`  // proved only
	ByPipeline  bool     `json:"byPipeline"`  // formalized only: the pipeline stated it for the proposer
	AmountCents *int64   `json:"amountCents"` // funded only
}

type Actor struct {
	Handle    string  `json:"handle"`
	AvatarURL *string `json:"avatarUrl"` // https://avatars.githubusercontent.com/u/<githubId>?s=64; nil when githubId is 0
}

type Subject struct {
	Kind  string `json:"kind"`  // problem | proposal | sponsor
	ID    string `json:"id"`    // problem id, or proposal id (c-<12 hex>); "" for sponsor
	Title string `json:"title"` // catalog title, proposal title, or sponsor name
}
```

Notes:

- Times: write a helper `iso(t time.Time) string` that returns `t.UTC().Format("2006-01-02T15:04:05.000Z07:00")`
  but with a literal `Z`. The repo already has one in `internal/profiles` (`jsISO`); it is unexported, so copy its
  body into `internal/activity` rather than importing.
- The avatar format matches `internal/profiles/accounts.go:25` but with `?s=64` (the strip shows 20px images).
- `Subject.Title` for a problem comes from `cat.Get(id).Title`. If it is empty, use the id.
- `ID` hashing exists so private document ids (a submission's `_id` is derived from the account and a nonce)
  never leave the server. For groups, the ID is the newest event's ID with `":g"` appended.

## 4. Grouping

File `internal/activity/group.go`. A pure function, no database, so it can be unit tested.

```go
const groupGap = 30 * time.Minute

// group joins events of the same kind by the same actor that are no more than groupGap apart.
// events must be sorted newest first. It keeps that order (a group sits where its newest event was).
func group(events []event) []Item
```

`event` is an internal struct with everything an `Item` needs plus `at time.Time`, `actorKey string`
(`"gh:<githubId>"`, or `"h:<lower handle>"` when githubId is 0, or `"pipeline"` for byPipeline) and
`groupable bool` and `truncated bool` (section 5).

Rules:

1. Walk the events newest first. Keep a map from `kind + "|" + actorKey` to the open group for that key.
2. An event joins the open group for its key when **both** are true: the event is `groupable`, and
   `group.oldest - event.at <= groupGap` (`group.oldest` is the time of the oldest event already in the group).
   Joining sets `group.oldest = event.at`, adds 1 to `Count`, and ORs `truncated` into `CountAtLeast`.
3. Otherwise the event starts a new group (Count 1) and, if groupable, becomes the open group for its key.
4. Not groupable: every `funded` and `sponsored` event, and every `proved` event with `firstProof: true`.
   These always stand alone and never become an open group.
5. Groups are not required to be next to each other in the list: @a, @b, @a within 30 minutes makes two items,
   @a (count 2) at @a's newest time, then @b.
6. The output keeps the newest-first order of each group's newest event.

Why chain by the oldest event (not the newest): a steady stream of one proposal a minute for two hours is one
burst, which is what a person sees.

## 5. The service

File `internal/activity/service.go`.

```go
const (
	perSource    = 200              // newest public events kept per source
	MaxLimit     = 50
	DefaultLimit = 20
	cacheTTL     = 10 * time.Second
)

type Service struct {
	db  *store.Store
	cat *catalog.Catalog
	now func() time.Time
	// one cached Feed of MaxLimit items; a request for fewer is cut from it
	mu      sync.Mutex
	cached  *Feed
	at      time.Time
	loading chan struct{}
}

func New(db *store.Store, cat *catalog.Catalog) *Service

// Feed returns the newest limit items (1..MaxLimit). The result is computed at most once per cacheTTL per
// process; callers that arrive while it is computed wait for that result.
func (s *Service) Feed(ctx context.Context, limit int) (Feed, error)
```

How `Feed` works:

1. Check `limit`: 0 means `DefaultLimit`; below 0 or above `MaxLimit` is an error the callers turn into 400
   (`apierr.New(http.StatusBadRequest, "bad_request", "limit is 1 to 50.")`). Export a sentinel or a
   `CheckLimit(n int) (int, error)` so REST and GraphQL say the same thing.
2. Cache: if `cached` is younger than `cacheTTL`, cut and return it. If another call is loading, wait on
   `loading`. Otherwise load. Use `context.WithoutCancel(ctx)` for the load so one cancelled request does not
   fail the others (as `internal/profiles/highlights.go:80` does). Do not cache errors. The pattern to copy is
   `cache[T]` in `internal/profiles/profiles.go:579`: copy it (it is unexported), do not import it.
3. Load the five sources one at a time. Apply status and kind predicates in MongoDB. Page candidates in the
   order in §2 using the last sort timestamp and `_id` as the cursor. For proposals, read two disjoint
   streams (with a review time, and with a missing or null review time), then merge by effective event time
   and `_id` before counting events toward the source limit. Formalizations use publication time and
   exclude rows without it.
4. Apply the remaining public-event checks in §2.1 before counting each candidate. Continue each source
   until it is exhausted or one more public event than `perSource` is found. Keep the newest `perSource`
   public events and mark the oldest kept event `truncated: true` if a further public event was found.
   Propagate read errors instead of caching an incomplete scan.
5. Merge all events, sort newest first (ties: by ID ascending so the order is stable), `group()`, keep the
   first `MaxLimit`, set `GeneratedAt`, store in the cache.
6. Return `Items[:min(limit, len(Items))]`. **Copy** the slice before returning so callers never share it.

Funded events whose subject is a proposal need the proposal's title and its withheld state. Read those in one
extra query: for each batch of funded candidates, collect the `c-…` ids not found in the catalog, then
`Proposals().Find({_id: {$in: ids}, status: "approved"}, projection {title, screening})`, and drop any
withheld or missing one.

Published formalizations need their problem's title: `cat.GetPublished(problemId)` gives both the check
and the title.

Empty database: return `Feed{Items: []Item{}, GeneratedAt: ...}`. `items` must be `[]`, never `null`.

## 6. Wiring

### 6.1 Indexes

`internal/store/schema_payments.go` around line 130, in the `CollBounties` list, add after `by_status_problem`:

```go
// The latest funded bounties, for the activity feed.
idx("by_status_funded", k("status", 1, "fundedAt", -1)),
```

Add proposal indexes for `(status, reviewedAt desc, _id asc)` and
`(status, createdAt desc, _id asc)` for the fallback read. Use `by_status_published` for formalizations,
with `(status, publishedAt desc, _id asc)`. Check the paging query plans against representative data and
extend the funding or proof index with the tie-breaker if needed. `EnsureSchema` creates the indexes at
start.

### 6.2 REST route

New file `internal/httpapi/activity.go`, a copy of the shape of `internal/httpapi/queue.go`:

```go
// The activity feed (docs/api.md, "The activity feed"; internal/activity).

func registerActivity(api *gin.RouterGroup, d Deps) {
	if d.Activity == nil {
		api.GET("/activity", notConfigured)
		return
	}
	api.GET("/activity", func(c *gin.Context) { activityRoute(c, d.Activity) })
}

// GET /api/activity?limit=20: the latest public events, newest first, bursts grouped. No sign-in.
func activityRoute(c *gin.Context, svc *activity.Service) {
	// parse ?limit= like queueRoute does: empty means default; not a number -> 400 bad_request
	// then activity.CheckLimit; then svc.Feed
	answer(c, feed, err, http.StatusOK, map[string]string{"Cache-Control": "public, max-age=10"})
}
```

- `internal/httpapi/router.go`: add `Activity *activity.Service` to `Deps` next to `Queue` (around line 97,
  with a one-line comment like its neighbours) and call `registerActivity(api, d)` next to
  `registerQueue(api, d)` (around line 199).
- `internal/httpapi/public_cache.go`: add to `publicCachePolicies`, next to `"/api/queue"`:
  `"/api/activity": {10 * time.Second, []string{"limit"}},`
- `internal/httpapi/graphql.go` line 18: add `Activity: d.Activity,` to the GraphQL deps.
- `cmd/server/main.go` around line 239, after `deps.Queue = queue.New(db, cat)`:
  `deps.Activity = activity.New(db, cat)`.

### 6.3 GraphQL

1. New file `internal/graphql/schema/activity.graphqls`, in the style of `queue.graphqls` (a comment line, a
   description string on each type and on fields whose meaning is not obvious):

   ```graphql
   # The activity feed (internal/activity).

   "GET /api/activity: the latest public events, newest first. Bursts by one account are one item."
   type ActivityFeed {
     items: [ActivityItem!]!
     generatedAt: String!
   }

   type ActivityItem {
     id: String!
     "proposed, formalized, proved, funded or sponsored."
     kind: String!
     at: String!
     actor: ActivityActor
     subject: ActivitySubject!
     count: Int!
     "The burst ran past what the server read: show the count as a minimum."
     countAtLeast: Boolean!
     firstProof: Boolean!
     byPipeline: Boolean!
     amountCents: Int
   }

   type ActivityActor {
     handle: String!
     avatarUrl: String
   }

   "problem, proposal or sponsor."
   type ActivitySubject {
     kind: String!
     id: String!
     title: String!
   }
   ```
   (`amountCents` is `Int`. Check how `BountyPool`/`Funder` in `payments.graphqls` type cents; use the same
   scalar they use.)
2. `internal/graphql/schema/schema.graphqls`: in `type Query`, next to `queueStats` (line 90), add:
   ```graphql
   "GET /api/activity?limit=: the latest public events, newest first (1 to 50, default 20)."
   activity(limit: Int): ActivityFeed
   ```
3. `internal/graphql/gqlgen.yml`, next to the `QueueStats` bindings (around line 164):
   ```yaml
   ActivityFeed:
     model: github.com/tinyhumansai/pol-golang-backend/internal/activity.Feed
   ActivityItem:
     model: github.com/tinyhumansai/pol-golang-backend/internal/activity.Item
   ActivityActor:
     model: github.com/tinyhumansai/pol-golang-backend/internal/activity.Actor
   ActivitySubject:
     model: github.com/tinyhumansai/pol-golang-backend/internal/activity.Subject
   ```
4. `internal/graphql/resolver.go`: add `Activity *activity.Service` to `Deps` (after `Queue`, line 41, with a
   comment `// Activity answers activity.`). Add `maxActivityPage = 50` to the const block of page sizes (it says
   "GraphQL refuses more instead of cutting"). Add the resolver next to `QueueStats` (line 732):
   ```go
   func (q *queryResolver) Activity(ctx context.Context, limit *int) (*activity.Feed, error) {
       if q.d.Activity == nil {
           return nil, notConfigured("The activity feed is")
       }
       n, err := activity.CheckLimit(intOr(limit)) // use whatever helper the file already has for *int; write one if not
       if err != nil {
           return nil, err
       }
       out, err := q.d.Activity.Feed(ctx, n)
       if err != nil {
           return nil, err
       }
       noteCache(ctx, 10*time.Second, 10*time.Second)
       return &out, nil
   }
   ```
5. Run `make graphql` (it runs gqlgen and removes `model/models_gen.go`). If gqlgen asks for resolvers you did
   not expect, a binding is wrong: fix `gqlgen.yml`, do not hand-write generated code.
6. `internal/graphql/schema_test.go`, `TestEveryRESTKeyIsInTheSchema` (line 27): add
   `activity.Feed{}, activity.Item{}, activity.Actor{}, activity.Subject{},` to the list (next to the
   `queue.Stats{}` line).

## 7. Tests

Run with `make check` (needs `make services`; see `04-release-and-checklist.md`). Every privacy rule needs its
own test: the repo rule is that a bug fix comes with a test, and these rules are the feature.

### 7.1 `internal/activity/group_test.go` (no database)

Table tests for `group()`:

- one event → one item, count 1
- same actor, same kind, 10 min apart, three events → one item, count 3, `At` and subject of the newest
- same actor, same kind, 31 min apart → two items
- a chain: events at 0, 25, 50, 75 min → one item, count 4 (each step is under 30 min)
- @a, @b, @a within 30 min → two items: @a count 2 first, then @b
- same actor, different kinds → separate items
- two first proofs by one actor 1 min apart → two items, both `FirstProof`
- a first proof between two plain proofs by the same actor → the first proof stands alone; the two plain ones
  group (count 2)
- funded ×2 by one actor 1 min apart → two items
- a pipeline formalization (`actorKey "pipeline"`) ×3 → one item, `Actor` nil, `ByPipeline` true
- `truncated` on the oldest event of a group → `CountAtLeast: true`
- output order is newest first by each group's newest event

### 7.2 `internal/activity/activity_integration_test.go` (MongoDB; skips without `TEST_MONGODB_URI`)

Copy `testStore(t)` from `internal/queue/queue_integration_test.go` (lines 24–45). Build the catalog with
`catalog.NewWithStore(t.TempDir(), db)` as that file does on line 239, and insert the problems the test needs
into `db.Problems()` (look at how the queue test inserts a problem, and at `store.ProblemDoc`). Use a fixed
`now` on the service.

One test per rule, each inserting one event that must show and one that must not:

- approved proposal shows as `proposed`; pending and rejected do not
- a withheld approved proposal (screening verdict `store.ScreenBlock`, or category `personal_data`) does not show
- approved proposal whose id is a published problem → subject kind `problem`; otherwise `proposal`
- proved answer shows; `not_proved`, `error`, `pending` do not
- a `pipeline-test` answer does not show
- an answer to an archived problem (`archivedAt` set) does not show
- `firstProof` is true only for `first_proof` and not provisional
- approved formalization of a published problem shows; `queued`, `invalid`, `checked`, `rejected` do not; one
  whose problem is not published does not
- a pipeline-drafted formalization shows with `actor: null`, `byPipeline: true`; so does handle `auto:pipeline`
- funded bounty shows with `amountCents`; `pending` does not; one on a withheld proposal does not
- active and past_due sponsors show with the name as title and no actor; pending, ended and failed do not
- **no private keys**: marshal the whole feed to JSON and assert it contains none of `email`, `nonce`,
  `stripe`, `screening`, `logTail`, `githubId`, and none of the raw `_id`s you inserted
- empty database → `items` is `[]` (marshal and check for `"items":[]`)
- limit: 0 → 20 items max; 3 → 3; the 51st item never appears
- cache: two calls within 10 s with a new document inserted between them return the same feed; after moving
  the service's clock past 10 s the new document shows (make the cache use `s.now()` so the test can move it)
- a proposal created before more than `perSource` other proposals still appears first when it was reviewed
  most recently, including with legacy proposals that use creation time
- a formalization created before more than `perSource` others still appears first when published most recently
- more than `perSource` newer withheld approvals cannot hide the next public proposal, and neither proposed
  nor funded events leak screening data
- `perSource`: insert `perSource + 5` proposals by one account within a minute → one item,
  `count == perSource`, `countAtLeast: true`. With exactly `perSource` public proposals and no further
  public event, assert the same count and `countAtLeast: false`.

### 7.3 `internal/httpapi`

Follow `internal/httpapi/queue_integration_test.go`:

- `GET /api/activity` → 200, `Cache-Control: public, max-age=10`, body has `items` and `generatedAt`
- With more than 20 available items, omitted `limit` and `?limit=0` both return 20 items.
- `?limit=abc` → 400 `bad_request`; `?limit=51` → 400; `?limit=-1` → 400
- with `Deps.Activity == nil` → 503 `not_configured`
- `public_cache_test.go`: if it lists the policies, add `/api/activity`

### 7.4 GraphQL

Add a case to the GraphQL tests in `internal/graphql` that asks
`{ activity(limit: 2) { items { id kind at actor { handle avatarUrl } subject { kind id title } count countAtLeast firstProof byPipeline amountCents } generatedAt } }`
and compares it to the REST body for the same data. Look for an existing test that compares a GraphQL field
with its REST route (search for `queueStats` in `internal/graphql/*_test.go`) and copy its shape.
With more than 20 available items, omitted `limit` and `limit: 0` both return 20 items.
`limit: -1` and `limit: 51` must return errors.

## 8. Docs

`docs/api.md`:

1. Add a section `### The activity feed (`internal/activity`, `internal/httpapi/activity.go`)` after
   "Pipeline stats" (line 102) in the "Public" part. Say: what it returns, the five kinds and their sources,
   the privacy rules (2.1) as a list, grouping (30 minutes, same account, same kind; first proofs, bounties and
   sponsors never grouped), `countAtLeast`, the limit (1 to 50, default 20), and caching (10 s in the browser,
   CDN and server; computed once per 10 s per replica).
2. In the "GraphQL" section (line 1125), add `activity(limit)` wherever the other root fields are listed.

## 9. Done means

- `gofmt -l .` prints nothing; `go vet ./...` passes; `make check` passes with `make services` running.
- `curl -s localhost:8080/api/activity | jq '.items | length'` prints a number with the dev server running
  against a seeded database (see `04-release-and-checklist.md`).
- A draft PR titled `feat(api): public activity feed (GET /api/activity, GraphQL activity)` with a body that
  lists the five kinds and the privacy rules. **Do not merge. Do not deploy.**
