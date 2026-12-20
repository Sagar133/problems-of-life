# Answers without pull requests (team#78): notes

Kept up to date by whoever works here, agent or person. Newest first.

## 2026-12-17: an open goal may have several parts

Many proposals claim two or three things at once, and the review rejects a formalization that leaves a part
out. Examples: c-791e351e8de0 asks for a proof of "all three parts" (angle, radius, factor); c-e7c542b71b44
for "more than half within 10 days" and "a limit between 60 and 75 percent"; c-11daf074b225 for "reaches if"
and "never reaches if". An open goal could state one part (`formalize.py` took one returned call, and
`render_goal` gave up on a theorem with more than one `show`), although totum and the judge already handle a
theorem that shows several statements (the pin of `an-evaporating-black-hole-grows-hotter` has two blocks).
- **Program.** `return show(a) and show(b)`, up to 8 parts (`MAX_GOALS`), of any kind, under the one `given`.
  The same part twice, or parts joined with `or`, is refused.
- **Statement.** Each part is rendered by `canonical_goal` as before; the blocks are sorted and joined with a
  line break (`canonical_goals` in `cli/pol.py`, used by `formalize.py`, `goal_statement.render_goal` and the
  certificate script of `pol check`). With one part the text is byte for byte what it was, so pinned problems
  are not touched (`test_one_goal_renders_as_before`).
- **Judging.** A proof must show exactly the parts, in any order: some of them, or an extra `show`, prints a
  different statement (`test_judges_need_every_goal`). That is the old rule, exactly one `show`, made general.
- **API.** No change needed: `checkStatement` and `CompleteFormalization` ask only that the statement starts
  with the theorem's name, is printable ASCII and fits; every part starts with the name.
- **Rollout.** Like #78: the backend bumps its `third_party/problems-of-life` gitlink, and its worker and
  judges pick it up. A `pol` older than the next release renders a several-part goal as "different
  statement" in `pol check`; the judges on the server are what decide.

## 2026-12-17: open goals may call 45 library programs, not 9

Asked for by Steven on Discord, after a read of the precise claim of all 1,431 approved proposals found none that
an open goal could state in full: `LIBRARY` in `verifier/formalize.py` let a goal call 9 programs.
- **What was enabled.** Every public function of the 214 programs at the 0.6.0 pin was called with positive
  unknowns; about 180 gave an exact formula. The ones that model a law a proposal would need went in: 99
  functions in 45 programs (motion and gravity, fluids and heat, circuits and magnetism, light, chemistry;
  the list with groups is in `docs/formalizations.md`). Left out: maths helpers (`calculus`, `columns`,
  `matrices`), the fixed example systems (`hamiltonian_motion`, `least_action`, `maxwell`), and functions
  whose formula has exp, log or sin (`kinetics.left_first_order`, `photon_scattering.share_left`,
  `optics.sine_after`, `circuits.discharging` and others): `canonical_goal` has no exact form for them, so
  `check` says "Use supported exact formulas". `currents.moment_of_loop` returns a vector.
- **Astronomy.** `check_astronomy` also counts a `curved_spacetime` formula (`schwarzschild_radius`,
  `bend_of_light`) as the physics a goal must depend on.
- **Test.** `test_every_enabled_function_renders_a_goal` runs each enabled function through `check()`, so a
  function added later that cannot render fails CI.
- **Found, not changed.** `electrostatics.force`/`potential_energy`, `magnetism.field_of_wire`/`field_in_coil`
  and `orbits.orbit_period` multiply by a decimal constant (Coulomb's constant, mu_0, 2 pi), so they are
  refused for every input ("is not exact"). They were listed before and stay listed; the test names them.
  For a period, `orbits.orbit_speed` with an exact bound on 2 pi works.
- **Still out of reach.** Laws (`@law`, such as `orbits.kepler_third`) carry their range with units, and an
  open goal cannot write a quantity with units, so a law's range check refuses it. Allowing `quantity("...")`
  in open goals would be the next step. Production still renders goals at the 0.4.0 pin until the backend
  bumps its `third_party/problems-of-life` gitlink.

## 2026-12-16, late: the pin moves to totum v0.6.0

`verifier/totum.txt` pins `git+https://github.com/tinyhumansai/totum@f7e2dec6bc6dd285d4b1c345e355072f04dedd27`
(tag `v0.6.0`, 170 commits after `f5708a7`); `verifier/totum-version.txt` says `0.6.0`. What changed
there that touches us:
- **Pinned statements.** ADR 71: the checker's text no longer depends on the proof. Unknowns get their
  numbers before the proof, the terms of a formula are ordered by what they are, and every bound of an
  unknown made with `above=` is printed. So one proof of a stored problem now prints
  `(729/15625000) * E * delta` where the pin, made at 0.4.0, says `delta * E`, and the judge answers
  "proves a different statement". Of 60 stored problems sampled from the public catalog, 4 could be
  proved by `show(claim)` and printed their pin at 0.4.0; all 4 print another text at 0.6.0. Every stored
  problem has to be pinned again from its reference proof (`skills/maintainers/add-a-problem/`, last
  paragraph). Nothing was re-pinned here: the reference proofs are kept by their authors, and a problem
  with answers keeps its statement (409 `statement_locked`). New open-goal pins (`# Totum open goal v1`)
  are rendered by `canonical_goal` and are not affected: `test_formalize.py` checks one against a 0.6.0 proof.
- **Open programs.** ADR 67: a theorem that reads an unknown (or `given`, `show`, ...) and shows nothing is
  refused, `sorry` or not. 46 of those 60 stored programs are refused by `totum --sorries` as published.
  Answers are not affected (they replace the `sorry`, and the sandbox runs them with `--no-sorry`), and the
  judge reads the program only as text. `verifier/formalize.py` now writes the goal in
  `def <theorem>_goal():` and leaves only `return sorry(...)` in the theorem, so its starter runs; the
  goal stays code, so the API's substance rules still see it.
- ADR 68: the certificate checker itself refuses a statement that concludes nothing (it was the judge's
  own check before). `test_judge.py` takes either refusal.
- No library program was removed or renamed: 192 became 214 (`cli/build_snapshot.py`). The vocabulary
  (`__all__`) is the same; `totum-vocabulary.json` only names the new commit. The landing example prints
  the same at 0.6.0. The certificate steps are the same set (`KNOWN_STEPS`).
- `data/clean/totum-world-gaps.json` keeps its own pin (`web/scripts/ingest-totum-world.ts`, `e7eb869`).

## 2026-12-14, night: the pin moves to totum v0.4.0, the PyPI release

The docs now tell people to install totum from PyPI: `pip install totum==0.4.0`, or one run of
`uvx totum@0.4.0 <file>`. PyPI's latest, 0.4.0, is tag `v0.4.0`, commit f5708a7, 69 commits after our
old pin 3ae335d (57 files under `src/` changed). Had the docs said `pip install totum` while the judges
ran 3ae335d, an answer could pass on a laptop and fail in CI. So the pin moved too:
`verifier/totum.txt` and `TOTUM:` in `check-answer.yml` and `judge-answer.yml` are now
`git+https://github.com/tinyhumansai/totum@f5708a7f9f13b90b3485c8284a8b93e84ce6865b`.

- The pin stays a git spec with a full commit: the batch judge refuses a totum installed with no
  commit, and the protocol carries the spec. Only the commit changed.
- `verifier/totum-version.txt` names the release (0.4.0). The site reads it through `virtual:repo-data`
  for the install lines (problem pages, join page, join.txt, llms.txt, the home page's `uvx` line).
  `test.yml` checks that the pin is the tag `v<version>` and that the pin installs that version.
- totum 0.4.0 needs Python 3.14 or later. On an older Python, `pip install totum` and `uvx totum` quietly
  get 0.3.0, which wants `.chem.py`; on this box uv's default Python is 3.12 and `uvx totum` did just
  that. So every command names the version. The runner's image moves from `python:3.12-slim` to
  `python:3.14-slim` (pinned by digest), since pip refuses 0.4.0 on 3.12 and every answer came back
  `infra: docker_error`. GitHub's `ubuntu-latest` is Ubuntu 26.04, whose `python3` is 3.14.
- Same verdicts: every judge, reduction and pol test passes under 0.4.0 with the same output as under
  3ae335d; the problem and the fixtures give the same exit codes and byte-identical proofs.json; the
  reference proof still prints exactly `statement.txt`. The landing example (README at v0.4.0, same
  program) prints the same output as before.
- `totum-vocabulary.json` is regenerated from v0.4.0: one new word, `comes_back`. It is the `__all__` of
  `totum` minus those of `totum.atoms` and `totum.molecules`, then those two, each sorted.

The answers API reads `verifier/totum.txt` from its copy of this repo, so pol batches move to 0.4.0
when the API server takes this commit.

## 2026-12-14, late: the pin moves to totum main (3ae335d)

`verifier/totum.txt` and both pull-request workflows now pin
`git+https://github.com/tinyhumansai/totum@3ae335ded48424242865c348ef441b1a4a7621be`, totum's main of
2026-12-14 (352 commits after 50ac9f0). What changed there that touches us:
- The package, the import and the command are `totum` (ADR 53). The judges, pol, the runner (it reads
  the `totum` console script of the install), the workflows and the tests use them.
- Programs end in `.totum.py`, and `*.chem.py` is refused with the name to use (ADR 54). So
  `problems/escape-for-good/problem.chem.py` is now `problem.totum.py` (`git mv`), and so are the
  fixtures. The runner mounts every answer at `/work/problem.totum.py`. The manifest's file name must end
  in `.totum.py`; the API and pol refuse `.chem.py` with the new name; judge.py refuses a pull request
  that changes `problem.chem.py` and says the file was renamed.
- A program is given totum's names without `from totum import *` (ADR 62). The line is still allowed,
  and the problem file keeps it. `from chemlean import *` now fails: no such module.
- certificates.py grew (integrals: open, closing, by parts, of waves, windows). The unknown-name
  refusal of #132 (`_plain_name`) is there unchanged, for both kinds of named atom. One new step,
  `window`, compares two integrals (atoms) and names no statement: added to `KNOWN_STEPS`, not to
  `NAMING_STEPS`. Only `use`, `kept` and a link of `joined` still name statements.
- The statement is unchanged: the reference proof prints exactly `statement.txt` at the new pin, and its
  proofs.json differs from the old pin's only in the `file` path, which the fingerprint leaves out.
  So a proof has the same fingerprint at both pins.

A batch claimed at the old pin is not judged: the runner finds no `totum` script and reports every
answer `infra: docker_error`; `judge.yml` installs that commit, which has no `totum` package, and
`batch_judge.py` exits 3 with one line. The answers go back in the queue past the deadline and run at
the new pin. pol is not live (`answer-intake.json` says pull-requests), so no such batch exists.

The landing example is the totum README's at 3ae335d, with the output pasted from a real run. Its
command installs the pinned commit with `uvx --from git+...@3ae335d`, because `uvx totum` gets PyPI
totum 0.3.0, which still wants `.chem.py`. Back to the README's command once PyPI catches up.

Not moved: the world map (`scripts/ingest-totum-world.ts`, `data/clean/totum-world-gaps.json`, at
e7eb869). At 3ae335d its `world.md` adds two gaps ("Genotype to phenotype", "Enzyme rates") and the
biochemistry and genetics rows; re-ingesting there is a change of its own.

## 2026-12-14: first build of the pol flow

What it is: contributors send an answer with `cli/pol.py`, signed with the SSH key on their GitHub
account. The API (Next.js route handlers, MongoDB, S3) receives it, a GitHub Actions run checks it in a
sandbox, a separate trusted job judges it, and the verdict is published on branch `ledger`. The pull
request flow keeps working beside it. Contract: `docs/answer-protocol.md`. Design: team#78 (the plan,
and the MVP agreed with Steve: one Next.js app, MongoDB, S3).

Built and tested locally:
- API: `src/app/api/**/route.ts`, logic in `src/modules/answers/` (server code behind
  `server.ts`), infrastructure in `src/shared/server/`. Intake checks the SSH signature, the GitHub
  account (by numeric id, so a renamed handle is never confused), the clock, the problem's statement
  version, the file's hash and size, duplicates and quotas, then stores the file in S3 by its sha256 and
  signs a receipt (Ed25519).
- Checking: the dispatcher starts `verify.yml` per batch (up to 20 answers, or after a minute); the run
  claims its batch once, bound to its run id; each answer runs in its own gVisor container (no network,
  CPU, memory, time and process limits, a watchdog); outputs go to S3 with presigned forms. `judge.yml`
  (reusable, so its OIDC token names it) never runs answer code and posts verdicts. Overdue runs are
  fenced and their answers retried: twice in batches, once alone, then marked for a person.
- Credit: first proof by receipt order, provisional until earlier answers are judged; copies of a
  certificate (same fingerprint) get nothing. The leaderboard and the problem page read the API.
- Public record: `ledger.yml` commits one new file per batch of verdicts to branch `ledger`; files
  chain by SHA-256 and are never edited.
- Tests: `npm test` (unit), `npm run test:integration` (MongoDB + S3 stand-in via compose.dev.yaml),
  `python3 cli/test_pol.py`, `verifier/test_batch_judge.py`, `verifier/sandbox/test_run_batch.py`.
- End to end on a laptop (dev server, compose.dev.yaml, Docker without gVisor, real totum at the pin,
  `scripts/dev/check-batch.sh` playing the two workflows): `pol submit` of the reference proof, of
  `return True`, and of a renamed copy of the proof gave receipts #1 to #3; the batch ran in the sandbox
  and was judged #1 proved, #2 not proved ("no theorem named..."), #3 proved with the same certificate
  fingerprint as #1 (so on a real problem the copy earns nothing). `pol status`, the problem page and
  the leaderboard showed the verdicts; the log needs the receipt's read token. `publish-ledger.py` wrote
  file 1 to branch `ledger` of a local bare repository, and a second run published nothing.
- Before any answer runs, the runner checks the sandbox once per batch: a known answer must write to
  `/out` and be read back. If not, every answer gets `infra docker_error` and is retried.

Security fix in the same change: totum is pinned at 50ac9f0 (totum#132), which refuses unknown names
that could imitate a statement. Both pull-request workflows and `verifier/totum.txt` move together, and
`problems/escape-for-good/statement.txt` is re-pinned (multi-word names now print in brackets:
`(G M)`). The batch judge also refuses non-plain names, duplicate unknown names and statements that
conclude nothing (`distrust()`); `verifier/judge.py` now runs the same check, so pull requests get it too.

Not done here, needs a person:
- Server setup in `deploy/README.md`: `.env.mongo`, `.env.local`, the S3 bucket and IAM user, the
  GitHub App, the repository variables, a ruleset on `ledger`. Approval for `ledger.yml` pushing without
  a person (AGENTS.md "Never").
- Decisions still open from team#78: are answers public before their verdict (built: private until
  judged), the answers' licence, the credit rules' details.
- Both judges still compare rendered text, now behind `distrust()` and the totum pin, which close
  every forgery found so far. A structured match is the real fix (with the totum maintainers).
- Not yet run anywhere: gVisor (`runsc`), a Linux Actions runner, real S3, the GitHub App and OIDC.
  The first real batch is the test; the runner's self-test stops a broken sandbox from judging.
- Problem status on the problem list still comes from the file's `sorry(`; the problem page and the
  leaderboard show pol verdicts. Switch the list once Mega Mind's problem browser lands.

## 2026-12-14 (later): review fixes

An independent review of the change found 27 problems (12 major, none critical). Fixed:
- Credit: per problem, across statement versions. Every status change marks the answer in the same
  write, and the scheduler finishes any recompute a request did not. (A report of merged pull requests to
  the API, `POST /api/pr-proofs`, was built here and removed the same night: see "One way in" below.)
- Batches: the deadline is set in the claim's binding write; a claim the server did not finish is
  finished by the same run claiming again; totum and each statement version are fixed per batch and the
  judge installs exactly that totum (the judge inputs name it). A check that never started (`started:
  false` in meta.json) is not counted; a batch that fails as a whole pauses dispatch (1 to 30 minutes);
  dispatch counts only answers a claim can take; the reaper rechecks live runs every 5 minutes.
- Intake: the time is checked before any GitHub request; limits are read before the file is stored;
  file writes are tracked and orphans swept after an hour; a purge and an intake of the same bytes hold
  the same lease; a site-wide queue cap (`MAX_PENDING`, new accounts at most half); key lists cached per
  handle (found or not) with a site budget of 600 reads a minute and no stale fallback while GitHub
  throttles; an answer that ended in `error` can be sent again under its first receipt.
- Scale: indexes for every scheduler and page query; the leaderboard is computed by the scheduler and
  keyed by GitHub id; problem pages read counts from an index, cached 10 s, and stop polling when hidden.
- Privacy and config: the checker's reason and `provedInstead` need the read token; empty `.env` values
  are unset; production refuses to start without its secrets; GitHub failures are 503, not 500.
- Workflows and deploy: `judge.yml` and `verify.yml` run under pipefail and a refused verdict POST fails
  the job; gVisor pinned to release 20261207.4 with in-repo sums (the old script's `latest/<arch>/runsc`
  download had started returning 404: gVisor now ships one tarball); the MongoDB healthcheck no longer
  puts the root password on a command line; pol refuses files over 262,144 bytes and bodies over
  300,000 bytes before sending.

Checked: 133 TypeScript tests (16 against MongoDB and the S3 stand-in), batch judge, pull-request judge,
pol (41), sandbox runner (27, real Docker), actionlint and shellcheck, both builds; then real batches on
a laptop: proved, not proved, ledger file 2 with each entry's totum commit.

Left as they are, for a person to decide: the trusted judges install totum from git with an unpinned
build backend; `deploy-site.yml` restores an npm cache that a sandbox escape on a verify run could write
(npm's integrity hashes are the guard); `.env.mongo` stays in the mongo container's environment.
Deploy order for later changes to the judge contract: the API first, then the workflow.

## 2026-12-14 (night): one way in

Rebased onto main (GitHub Pages retired, so API routes are plain `route.ts` and the scheduler starts from
`src/instrumentation.ts`); draft PR #20.

Decided with the user (option A of three): answers arrive one way at a time, never both, because pull
request answers cannot join pol's batches (two runner jobs each, against about two per 20 with pol), need
a second judge and pipeline, and need syncing to keep credit fair. One switch,
`data/clean/answer-intake.json`:
- `"pull-requests"` (committed now): the site renders exactly as main does; pol is not shown anywhere;
  pull requests are checked and merged as before. The pol API takes pipeline tests only (409
  `send_as_pull_request` for real problems), so it can be tried end to end without a second way in.
- `"pol"` (the go-live pull request): the guide, join.txt and problem pages show only pol; problem pages
  list answers live and the leaderboard fills from the API; `check-answer.yml` runs nothing for an answer
  pull request, and `judge-answer.yml` replies with the `pol submit` command for it and closes it.
Removed as no longer needed: `POST /api/pr-proofs`, the `pr_proofs` collection, cross-path credit
ordering, judge-answer's report step and `id-token` permission, judge.py's fingerprint.

Later, pull requests could come back as a front door (option B): a trusted workflow reads the changed
file, never runs it, submits it into the pol queue for the pull request's author, and closes the pull
request with the receipt. That needs a new intake endpoint and arrival order by the pull request's time,
and nothing built here stands in its way. Not decided: Steve and Mega Mind should confirm A before the
go-live pull request.

Decided by the issue's owner the same night: one way in, by command (pol) once live; both ways later
(pull requests as a front door, option B, after go-live). Still open: the yes for `ledger.yml` pushing
without a person.

The database no longer depends on rollout order: on a first start without the logins from `.env.mongo`,
`deploy/mongo/entrypoint.sh` waits ("waiting, not started") instead of creating a database with no
users; with the file, `docker compose up -d mongo` starts it properly, and later starts never need the
file. Tested on the production `mongo` service: no file → waits; file → starts, app login works; file
deleted afterwards → still starts. The go-live order is in `deploy/README.md`.

A fresh review of the go-live steps (11 findings) added: Docker Compose v2.24.0+ on the server before the
first deploy, a Cloudflare rule so programs reach `/api/`, the API rule above, a User-Agent for the
ledger job, safer key and secret handling on the server, and backups that keep the root password out of
`ps`. All in `deploy/README.md`.

## 2026-12-14: the site is a Vite app; the API moved out

- `nextjs/` is now `web/`: a Vite + React 19 + Tailwind 4 single-page app with `react-router` (library mode,
  `createBrowserRouter`). Same URLs: `/:lang`, `/:lang/problems`, `/:lang/problems/:id`, `/:lang/join`,
  `/:lang/leaderboard`, `/:lang/design-system`; `/` goes to the best language from `navigator.languages`.
- The server half is gone from this repo: `src/app/api/`, `src/shared/server/`, `instrumentation.ts`, the
  server libs of `src/modules/answers/`, their tests, the Dockerfile, both compose files, `deploy/` and
  `deploy-server.yml`. The API (same `/api/*` endpoints and JSON shapes, `docs/answer-protocol.md`) is
  a separate service.
- Repo content (`problems/`, `data/clean/`, the `check-answer.yml` pin) is still read at build time, now by a
  Vite plugin (`web/vite/repo-data.ts`, the module `virtual:repo-data`). `robots.txt`, `sitemap.xml`,
  `manifest.webmanifest` and `join.txt` are written into `dist/` at build (`web/vite/site-files.ts`).
- Dev: `cd web && npm install && npm run dev` (port 5173), `/api` proxied to `http://127.0.0.1:8080`
  (`POL_API_URL`). Fonts come from `@fontsource` packages; the theme cookie is applied by an inline script
  in `web/index.html`.
- The search box of both filter bars on `/:lang/problems` is now a magnifier button
  (`web/src/modules/problems/components/SearchToggle.tsx`). It opens to a 16 rem field and stays open while
  the URL holds a search. The old field took most of the row and showed two focus marks at once: its own
  border and the site-wide `:focus-visible` outline in `globals.css`, which sits outside Tailwind's layers
  and so beat `focus:outline-none`. The field now shows only its border (`outline-none!`).
- The API has its own host, `https://api.problemsoflife.xyz` (nginx on the server, the same API containers
  behind one upstream, so more instances can be added). The site reads public data through `apiUrl()`
  (`web/src/shared/site.ts`, `API_URL` at build time); sign-in stays on `problemsoflife.xyz/api/auth/*`,
  where its cookie lives. `pol` defaults to the api host; `https://problemsoflife.xyz/api/*` still works
  for older installs.

## 2026-12-15: answer intake says pol

- `data/clean/answer-intake.json` now says `"pol"`. What changes, and when:
  - At merge, `check-answer.yml` (it reads the base branch) runs nothing for an answer pull request.
    `judge-answer.yml` (it reads main) replies with the answer's `pol submit` command and closes it.
  - Once tinyhumansai/pol-golang-backend bumps `third_party/problems-of-life` to this commit and deploys,
    the API sends `intake: "pol"` (`GET /api/catalog/site`). The site then shows only the pol guide, and
    the API takes pol answers to real problems. Until then it answers 409 `send_as_pull_request`.
- Merge only once the API takes answers: `/api/health` ok (on 2026-12-15 it answers 503, not configured),
  a quiet test with the pipeline-test problem passed, and the API's deploy works. Bump the submodule right
  after the merge. Until the bump, the site still says "open a pull request", while those pull requests are
  closed and pointed to pol.
- `data/clean/README.md` and `CONTRIBUTING.md` now say where the switch is read (the API, not the site
  build) and what each value does.

## 2026-12-15: proofs on the problem page

- `docs/answer-protocol.md` section 12, "Reading a proof": `GET /api/problems/{id}/proofs`,
  `GET /api/submissions/{id}/proof`, `/files/{name}` (and `/file`), `/proof.zip`. Proved answers only,
  the workspace archive's rule; every other answer is the same 404. The read side speaks of a list of
  files, so answers with several files need no change here.
- The problem page shows "Proved by @handle" under the title, and the first proof's source in full
  below the statement: one numbered code panel per file (a tab each when there are several), copy,
  download, raw, and "Download proof (.zip)". Other provers open one at a time.
- A server without the proofs route answers 404: the badge then comes from `firstProof` on the answers
  list and no code is shown (`modules/answers/lib/use-proofs.ts`).
- `CodeBlock` takes `lineNumbers`.

## 2026-12-15: proofs and reductions in a code viewer

- `CodeViewer` (`web/src/shared/design-system/code-viewer/`): tabs for the open files, the path, the code
  numbered in a fixed-height panel, and an explorer (folder tree, `role="tree"`, arrow keys) and a search
  across every file on the right. Files are `{path, text | loader, size, sha256, main, language,
  rawHref}`; each loader runs when its file is first opened, or when a search needs it. The main file is
  starred and opens first. Copy, download, open raw, an `actions` slot and an expand toggle (Escape
  leaves it). Below `md` the explorer is a drawer behind a "Files" button. `deepLink` reads and writes
  `#file=<path>&L=<line>`; clicking a line number links to it. The pure parts (tree, search, hash) are in
  `model.ts`.
- Proofs use it in place of the per-file tabs. The first proof's viewer follows the page hash; each
  "Also proved by" proof opens in its own viewer. The zip is the viewer's "Download all (.zip)". With one
  file the explorer starts hidden (its toggle shows it): a tree of one file says nothing.
- A parent's reduction tab shows its source in the viewer: `<parent>/reduction.totum.py` (the plan, from
  the catalog detail, starred), `<parent>/problem.totum.py` and `<piece>/problem.totum.py` for each piece,
  fetched from `GET /api/catalog/{id}/problem.totum.py` when opened. No new route.
- Proof file names with folders are fetched as `/files/<encodeURIComponent(name)>`, so `lib/x.py` is sent
  as `lib%2Fx.py`; the multi-file answers work decides how the API reads it.

## 2026-12-16

Answer intake limits reset hourly and allow 10 submissions for GitHub accounts under 30 days old, or 100 for established accounts. Maintainers are exempt.

## 2026-12-16: llms.txt and join.txt for pol 0.4.0

- The install lines pin totum again: `python -m pip install totum==<verifier/totum-version.txt>`
  (`totumInstall` in `web/src/modules/problems/lib/answer-commands.ts`). The join page and problem pages
  read the release from the catalog's `totumVersion`; join.txt and llms.txt get it from the API, which
  reads the same file. `home.index.pypi` carries `{install}` for it.
- llms.txt lists the Formalize page. The Formalize section sends drafts with `pol formalize <c-id> ...` or
  `submit_formalization`, and reads them with `pol formalizations <c-id>`. Everything needs pol 0.4.0 or
  later, said once in `llms.help`; older releases are not supported.
- An answer is 1 to 32 files (manifest v2), not one file. The hourly limits are by GitHub account age.
  Voting and funding are on the website only, signed in.
- The library count (192) matches `cli/problemsoflife/data/totum-pin.json`; the API's test checks it.

## 2026-12-16: pol 0.4.1

- The minimum is pol 0.4.1, the first release that pins totum 0.6.0 as the judges do. pol 0.4.0 pins
  totum 0.4.0 and renders the old starter.
- The Formalize section names the four topics (physics, chemistry, astronomy, quantum), says where
  submit_formalization saves a program sent as text (`./problemsoflife/formalizations/<c-id>.totum.py`),
  and names the my_formalizations tool beside `pol formalizations <c-id>`.
- join.txt ends with a line (`join.formalizeTxt`) that points to that section of llms.txt.

## 2026-12-18: the judge names what differs (team#92)

- A valid proof of another statement was refused with one sentence, "a different statement". 14 answers got
  it under totum 0.6.0 (16 and 17 Dec, 12 problems). The two read in full had added assumptions the problem
  does not give (`w2 > 0`; `Cw > 0 and L > 0`), so the refusals were right, but the authors could not tell.
- `judge.different_statement` now lists what differs, clause by clause, from the two texts as data: an added
  or a left-out assumption (`given`, `at first`, `at every moment`), an added or a missing claim (`so`), other
  lines, the name, and the number of parts. At most 6, then "and N more". Both judges use it; the verdict and
  `provedInstead` are as before. Tests: `verifier/test_statement_difference.py`.
- Found on the way, not fixed here: totum 0.6.0 prints some terms in another order than the totum that
  pinned the older statements (`-T1 + T2 > 0` against `T2 - T1 > 0`, an-evaporating-black-hole-grows-hotter),
  and `normal()` compares text. Such a problem's pin cannot be matched until the comparison or the pin changes.
- `cli/pol.py` keeps its own one-sentence copy for its local check (line 1293); it is one file and cannot
  import the judge.

## 2026-12-18: the checker says why totum could not read a goal (team#92)

- On 18 Dec the pipeline's repair model (Claude Opus) rewrote two theory drafts, and the checker refused both
  with one sentence, "Totum could not read the goal. Check the syntax, units and comparisons in the model."
  Under it were two different causes: `unknown("hbar", "J*s")` (totum: "cannot read 'J*s' in the unit
  'J*s'"; units take spaces, "J s") and `b = gamma / sqrt(T * rho)` above the theorem (totum: "'T rho >= 0'
  does not hold in every case"; top-level lines run before `with given(...)`). The repair's second round is
  shown only the checker's error, so it could not fix either.
- `formalize.unreadable` now gives totum's own words for a `ChemError`, and the line for a `SyntaxError`, with
  a hint for those two traps. Other exceptions (internals) keep the plain sentence. At most 480 bytes, as the
  API refuses a checker error over 500. Tests: `UnreadableSaysWhy` in `verifier/test_formalize.py`.

## 2026-12-20: starter guidance for library laws

PR #141 keeps the library argument-count check from main before evaluating a law.
The formalizer evaluates the law once and records any extra range statement for
the starter note. Calls above the theorem are excluded from that note.

Generated comments use at most eight characters of source indentation. The law
note is omitted if it would push the starter over the existing 32 KiB limit.
PR #141 also incorporates the partial countdown example check from PR #116.

## 2026-12-20 · Partial countdown examples

The formalization checker substitutes the numbers in a partial `happens` example and refuses a countdown condition Totum can prove false for every remaining value. PR #116 adds a test for `5 - x - v * v` at `x == 6`.

## 2026-12-20 · Starter guidance with Totum 0.10

PR #141 preserves the exact-input check for `fine_structure.lande_factor`. A law that adds a
range statement uses the goal-function starter, since Totum 0.10 rejects that statement inside
`with stated`. The regression checks that a goal with a theorem example is accepted and that
its starter includes the formula note.
Calls in the theorem decorator's example run outside the theorem body. They leave the runnable
starter and its guidance alone.

## 2026-12-20 - Review follow-ups

Went through the review feedback on #116 to #143 again. One item on a merged PR was still open: a refusal that
quotes a counterexample (#140) was returned unbounded, and the API refuses a checker error over 500 bytes.
`formalize.main` now cuts a refusal to `MAX_ERROR_BYTES`, as it already did for totum's own errors.

## 2026-12-20 · PR #144 merge

Kept the partial countdown example from main and the refusal byte limit notes from PR #144.
