# 04: Toolchain, checks, release order, acceptance

## 1. Toolchain on this Mac (once)

Checked 2026-12-18: Go is not installed and Docker is not running.

```sh
brew install go                 # the backend's go.mod asks for Go 1.26; Homebrew's stable (1.27.x) builds it
go version
open -a Docker                  # Docker Desktop; install with `brew install --cask docker` if it is missing
docker info >/dev/null && echo docker ok
```

Backend services (MongoDB as a replica set on 127.0.0.1:27027, Moto S3 on 127.0.0.1:4566):

```sh
cd /Users/cyrus/Desktop/Code/pol-golang-backend-activity   # the worktree from 01, section 0
make services                   # docker compose -f compose.dev.yaml up -d --wait
make check                      # gofmt, go vet, every test including the MongoDB ones
```

**Never** run `docker compose up` with the backend's `compose.yaml` (no `.dev`): on the server that name is the
live project. Only `compose.dev.yaml`, through `make services`.

Running the API locally for the site: `cp .env.example .env` (fill nothing secret; the defaults run locally),
then `make dev` (API on :8080). In another terminal, from this repo's `web/`: `npm run dev` (site on :5173,
`/api` proxied to :8080). A fresh local database is empty, so the strip shows its empty state; the
integration tests are where the events are checked.

Site toolchain: Node and `npm` already work in `web/` (`npm ci` once).

## 2. The checks

Backend, from the backend worktree:

```sh
make graphql     # after any .graphqls or gqlgen.yml change; commit what it generates
make check
```

Site, from `web/`:

```sh
npm run codegen  # after any .graphql or schema copy change; commit what it generates
npx tsc -b && npx eslint . && npm run check && npm test && npm run build
npx vite preview # and open the pages listed in 02, section 11
```

If a check fails, fix the cause. Do not skip, disable or loosen a test or a lint rule to get through.

## 3. Pull requests

Open every PR as a **draft**, then stop and tell the person. **Never push to `main`, never merge, never deploy**
(both repos' rules: "Push or merge without a person saying so" is under Never). Never commit `.env`.

The release table in `notes.md` lists the two backend PRs, the strip, the three site waves, and the gitlink bump.
PR bodies should say what changed, why, and which checks passed. Include screenshots at 390/768/1440px
for site PRs and list the feed's privacy rules in backend #82.

## 4. Release order (a person does each step)

The API image reads its persisted GraphQL IDs from
`third_party/problems-of-life/web/src/shared/graphql/generated/persisted-queries.json`.
Release the strip and waves 1–3 together so each site's queries and fields are available when it goes live.

1. **Hold production site deployments before merging #126.** Confirm that `deploy-site` waits for manual
   approval in the `production` environment. If it does not, have a maintainer set up the hold before merging.
   Let any run that already passed the gate finish before starting. Keep the hold through step 5.
2. **Merge backend #82, then #85.** Retarget #85 to backend `main` after #82 lands and make sure it contains
   #82's changes. These supply the feed, waiting count, rank change and profile activity fields.
3. **Bring the strip and waves 1–3 onto site `main` in dependency order.** Review the diffs for #126,
   #128, #129 and #130. A merge into a feature branch still needs to reach `main`. Compare each wave's
   changes with the branch being released, including closed PRs and squash merges. Retarget open stacked
   PRs after their parents land, and open a follow-up for any missing changes from closed PRs. Verify that
   all four sets of changes are present on `main`, then record the final site SHA. Keep each push-triggered
   production run on hold.
4. **Advance the backend gitlink to the final site SHA.** Open and merge the backend gitlink PR on top of
   #82 and #85, then rebuild and deploy that API image. Keep any persisted IDs used by the currently
   served site available through the switch. If the new manifest removed or replaced one of those IDs,
   include the old query alongside its replacement in the API for the transition.
5. **Verify production API compatibility before approving the site run.** Check that `GET /api/activity`
   returns the feed with `Cache-Control: public, max-age=10`. Diff the live and target site manifests.
   Send the persisted GET requests for the new or changed IDs using valid variables, including `Activity`,
   `HomeStats`, and the wave queries for the leaderboard and profile. Require the expected fields and no
   GraphQL errors, even for HTTP 200. Verify that superseded IDs still in use by the live site work too.
6. **Deploy the site at the verified SHA.** Cancel held runs for intermediate site commits so they cannot
   deploy afterward. If there is no run for the verified SHA and it is still the tip of `main`, manually
   dispatch `deploy-site` on `main`. If `main` has advanced and there is no run for the verified SHA,
   repeat steps 3–5 for the new target. Confirm the held run's head SHA matches the verified SHA before
   approving it. On the live site, check the strip on `/`,
   its absence on `/login`, and the home, queue, leaderboard and profile views. In the Network panel, check
   that the activity poll uses the persisted ID and that repeat requests can hit the CDN cache.

### Rollback

For a production rollback, hold or cancel queued site deployments and roll the site back to the previous
known-good image. Keep the API fields and IDs that image uses available and verify its persisted requests
and affected pages. Roll back the API only if the site version now serving can use that API image.

If reverting on `main`, revert the commits that actually landed there. Revert a combined release as one
change. For separate commits, revert the waves in reverse dependency order before reverting the strip. Hold the automatic deploys until the final rollback SHA is ready.
Verify its persisted IDs on the API and deploy that SHA. The backend fields can stay.

## 5. Acceptance list (tick every line before calling it done)

Backend

- [ ] `GET /api/activity` returns `{items, generatedAt}`; `items` is `[]` when empty, never `null`
- [ ] the five kinds come from the sources in `01` §2, newest first
- [ ] privacy: pending/rejected/withheld proposals, failed answers, pipeline tests, archived problems,
      drafts, unfunded bounties and inactive sponsors never appear; no private keys in the JSON (tested)
- [ ] bursts by one account within 30 minutes are one item with a count; first proofs, bounties, sponsors never grouped
- [ ] `countAtLeast` is true when the backend marks a burst truncated per `01` §§4–5. A burst that reaches
      200 and exhausts its source has an exact count.
- [ ] REST and GraphQL accept limits 1 to 50. Test that omission and explicit zero both use 20,
      and that negative values and values above 50 return 400 (REST) or an error (GraphQL).
- [ ] `Cache-Control: public, max-age=10` on REST and GraphQL; server cache 10 s; one load per 10 s per process
- [ ] index `bounties.by_status_funded` created at start
- [ ] `TestEveryRESTKeyIsInTheSchema` lists the four new types
- [ ] `docs/api.md` has the section and the GraphQL field
- [ ] `make check` passes

Site

- [ ] the strip is directly under the header on every page but `/login` and `/welcome`, and scrolls away
- [ ] it reserves 36px while loading; nothing on the page moves when the data arrives
- [ ] it scrolls at about 40px/s without a jump at the loop point; new data swaps in at the loop point
- [ ] hover, keyboard focus and the button pause it; the button's accessible name gives the current Pause or Play action
- [ ] reduced motion: no scrolling; one item at a time every 6 s; pausable
- [ ] the hidden copy is `aria-hidden` with untabbable links; no `aria-live`
- [ ] words: "proved", "first proof", "200+"; no "solved", no exclamation marks; all strings in `en.json`
- [ ] one Activity poll every 15 s while the tab is visible, shared by the strip and home list
- [ ] 503 or a first error renders nothing; a later error keeps the last items
- [ ] no horizontal overflow at 390, 768, 1440px; dark and light themes readable
- [ ] `tsc`, `eslint`, `npm run check`, `npm test`, `npm run build` pass
- [ ] a dated entry in `notes.md`
- [ ] production API serves the verified site's persisted IDs before its held deployment is approved

## 6. Handing this to an implementing model

Give it one document at a time, in this order, with this prompt:

> Implement `docs/projects/2026-12-18-live-activity/0N-….md` exactly. Read `notes.md` in that folder and the
> repository's `CLAUDE.md` / `AGENTS.md` first. Where the doc says "check" or "read first", do that before
> writing code. If something in the code does not match the doc (a file moved, a helper has another name), follow
> the code, keep the doc's intent, and write the difference in your final message. Do not push, merge or
> deploy. Stop after opening a draft PR and list: what you built, the check commands and their output, and
> anything you could not do.

Implementation order is `01`, `02`, then `03` wave by wave. A person follows §4 for production release.
