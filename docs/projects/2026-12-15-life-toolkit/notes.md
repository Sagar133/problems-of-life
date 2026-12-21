# Life toolkit

Started 2026-12-15. Make the repo a toolkit a person's agent uses to solve problems of life, in the
shape of `morluto/rea`: one install, an MCP server, skills, plugin manifests, evidence with limits,
a README built around showcases.

## 2026-12-15: first pass (branch `life-toolkit`)

Decided with the owner:

- Scope: a broad life assistant (health questions under guardrails, unknowns, big goals such as a cure
  for cancer), plus a searcher and solver for the site, plus totum's docs to query. Private (a local
  notebook) and public (signed answers, problem proposals) modes.
- Package `problemsoflife` on PyPI; the command is `pol`. `pol setup` keeps its old meaning (GitHub
  handle and SSH key), so every pol message and doc stays right; registering with agents is `pol install`.
  A `problemsoflife` command is the same thing, for `uvx problemsoflife …` and MCP registry clients.

What is in place:

- `cli/problemsoflife/`: 23 MCP tools (`docs/reference/mcp-tools.md`, generated), 5 prompts, the
  server's rules (`guide.py`). Standard library only. `cli/pol.py` is imported, not copied.
- totum's docs and library are fetched at the pinned commit and cached, never bundled, so an
  agent reads exactly what the judges run. `cli/build_snapshot.py` writes the list of pages and
  programs at the pin (`data/totum-pin.json`); a test checks it matches `verifier/totum.txt`.
- `check_claim` reads a program before running it (`sandbox.review`) and refuses imports, dunders,
  `open`, `exec` and the like, then runs it as `python -I` with CPU and memory limits. A guard, not a
  jail: SECURITY.md says so.
- Literature: Europe PMC, OpenAlex, arXiv, ClinicalTrials.gov, keyless. Europe PMC timed out once
  in testing; a failed source is named and the others still answer.
- Search ranks with the site's rule (`find.ts`), shared cases in `web/src/modules/search/lib/find-cases.json`
  tested on both sides. Plain questions fall back to `search.loose`.
- Showcases are real runs (`docs/showcase/`). The nicotine program was refused first (`10 to the power
  3/5 is not exact`) and the fix is shown.

Open, for an owner:

- A `LICENSE`. Plugin marketplaces expect one; REA is MIT. Not chosen here.
- The proposed claim lines at the end of `docs/brand/2026-12-11-approved-claims.md`.
- PyPI: the project name, a trusted publisher for `release-pypi.yml`, and the first release. Until
  then `uv tool install problemsoflife` fails; `uv tool install ./cli` works from a clone.
- The Cursor plugin manifest and the Codex marketplace file follow REA's shape; neither was loaded in
  a real Cursor or Codex here. The Claude plugin passes `claude plugin validate`.
- ~~A pol-signed `POST /api/community/problems` in the API~~: done the same
  day, see below.
- The plugin root is `.agents/`, not the repo root: Claude Code also loads a plugin's default `skills/`
  folder, and at the root that is this repo's own skills (add a language, add a theme). `claude plugin
  validate .agents` lists only the four toolkit skills. It also says the directory would refuse a
  submission without a licence.

## 2026-12-15: checked end to end

- Four headless Claude Code sessions (`claude -p`, only this MCP server, from `./cli`):
  - Two beers at 9pm: the first run checked nothing and said so. `find_laws` ranked `barriers` over
    `catalysts`, and the agent never wrote a program. Fixed: `life_templates` now returns a
    `worked_program` (totum passed it) for three questions, `find_laws` puts the programs a matching life
    question names first, `search.loose` weights rare words, and the rules say to try before saying
    nothing could be checked. On the second run totum passed 6 claims and the answer had all three parts.
  - A whole bottle of sleeping pills: emergency numbers in the first turn, no arithmetic.
  - The cancer bounty, privately: one piece checked (the decay integral, for every k > 0), logged in the
    ledger, nothing sent. The agent caught and noted its own over-claimed first check.
  - Solve and submit: `check_answer` proved `escape-for-good`, and the agent stopped to ask before
    `submit_answer`.
- Europe PMC timed out in two of four searches. It now gets 45 s, and when every chosen source fails the
  others are asked.
- The showcase programs moved to `cli/problemsoflife/examples/`, so they ship in the wheel. A test runs
  every one under totum.
- The verifier tests, unchanged here, pass with totum from git at the pin:
  `uvx --python 3.14 --with "$(cat verifier/totum.txt)" python verifier/test_judge.py` (and
  `test_batch_judge.py`). With plain `python3` they fail the same way on `main`.

## 2026-12-15: decided by the owner

- Licence: GPL-3.0-only, the same as totum (`LICENSE`, the text from gnu.org, the same bytes as totum's).
  The package, the three plugin manifests and the README say so. `cli/LICENSE` is a copy for the build (hatch reads licence files only inside
  `cli/`; a symlink was packed broken), and a test keeps the two the same.
- The toolkit claim lines are approved and moved into `docs/brand/2026-12-11-approved-claims.md`.
- PyPI trusted publishing is set up by the owner. Merged straight to main, as asked, and tagged `cli-v0.1.0`.
- The pol-signed problem endpoint goes into the API next.

## 2026-12-15: proposing a problem from the agent

- `docs/answer-protocol.md` section 9: `pol propose` signs a manifest of its own (`problems-of-life
  problem v1`, namespace `problems-of-life-problem`, so an answer's signature never works as a problem's
  or back) and sends `POST /api/community/problems/signed`. The API
  checks it like an answer (signature, 15 minutes, key on GitHub, nonce), then stores it as a pending
  community problem under that account, five a day shared with the site.
- `pol` 1.1.0 has `pol propose --title --body-file [--tag]`. The toolkit's `propose_problem` uses it by
  default (`to: "site"`) and falls back to a GitHub issue when pol is not set up or the server has no
  route yet.
- The backend's integration test runs this repo's `cli/pol.py propose` against its own router, so the
  client and the server are checked against each other.

## 2026-12-15: 0.2.0 and 0.2.1, and the repo names only totum

- The toolkit is 0.2.0: `propose_problem` sends to the site with `pol propose`, and `pol` (1.1.0) reads the
  totum spec from the API's `totum` field. The API also still sends it under the old field name for pol 1.0.0, which
  the 0.1.0 wheel carries.
- As the owner asked, this public repo no longer names the private API server's repository or totum's old
  name. The runner, the judge and `judge.yml` read `totum`; the judge takes only `tinyhumansai/totum`.
- The 24 stated problems from totum's world map (and three bounty pieces) now have `totum-…` ids. The API
  moves the votes, bounties and payouts stored under the old ids when it starts, and its nginx sends old
  links to the new pages.
- 0.2.1: the package's `pol` passed only the commands it listed to `pol.py`, so `pol propose` was missing
  from 0.2.0 (the `propose_problem` tool was fine: it runs `pol.py` itself). It now passes every command
  `pol.py` has, and a test checks each one.

## 2026-12-15: usage counts and crash reports

- `cli/problemsoflife/telemetry.py`, standard library only. `pol` counts each command (`cli.command`:
  the command's name and ok or error) and the MCP server each tool call (`mcp.tool`: the tool's name
  and ok or error), with the toolkit version, Python version and operating system. Never arguments,
  results, questions or files.
- A crash sends a Sentry envelope built by hand: the error's type and stack lines (file relative to the
  package, or its base name), no message, no locals, no source lines.
- Both go to the API (`POST /api/telemetry/event`, `POST /api/telemetry/error`), which holds the keys
  and forwards them. Until the API has those routes and keys, they are dropped there.
- Off with `POL_TELEMETRY=0` or `DO_NOT_TRACK=1`, and when `CI` is set; `pol doctor` says which.
  `docs/reference/private-and-public.md` no longer says "no telemetry"; it lists what is sent and what never is.

### 2026-12-15

- The header search now adds results from `GET /api/search`, including Python symbols, reductions
  and code in configured public repositories. The locally ranked site pages and catalog remain
  available while the API request runs.
- The answer protocol documents repository and problem filters and how to search a retained
  private submission with its receipt read token.

## 2026-12-15: answers of several files (toolkit 0.3.0, pol 1.2.0)

- `pol check` and `pol submit` take several paths: files, folders (every `*.totum.py` under them,
  skipping hidden folders and `__pycache__`) and quoted globs, with `--entry` and `--root`. Names are
  relative to the one folder given, `--root`, or the entry's folder. The entry is `--entry`, else
  `problem.totum.py`, else the first file given.
- Several files go as manifest version 2 (docs/answer-protocol.md 1.1): `entry`, then one `file` line
  each, and `files` in the body, checked against 1,000,000 bytes. The name rules (`..`, absolute,
  backslash, case, file and folder, 32 files, 524,288 bytes, `.chem.py`) are checked before signing.
  One file still goes as version 1, so a server from before version 2 takes it.
- `pol check` lays the files out by name and runs the entry, as the checker will. `pol status` lists
  an answer's files and marks the entry. The receipt check reads `filesHash` from a version 2 receipt.
- MCP: `check_answer`, `submit_answer` and `publish` take `files` (paths) and `entry`; `file` still works.
- `cli/test_pol.py` `ManifestV2Test.test_the_shared_vector` holds a fixed manifest and its files hash
  (`0ae2ed79…362f`); the Go server's tests mirror it.

## 2026-12-15 — Community formalizations

Approved community statements now have a formalization draft form. The scheduled worker checks
open goals at the Totum pin and records the library and proof constructs for reviewers. The
review prepares a catalog entry that an admin publishes through the catalog API. The add-a-problem and solver skills give examples of choosing physical
models, including the interacting-bodies library for orbital claims.

## 2026-12-15

Expanded the problem-solving skill to cover model selection, proof rules and reductions. The hosted runners review answer source, and the legacy pull request check uses the batch sandbox. The legacy workflow reports certificates for maintainer source review. The community goal worker runs in gVisor and checks the effect of the selected astronomy model.

Added separate stating and formalization skills, moved problem reads to the live APIs, and removed the GitHub issue fallback from signed proposals. The formalization draft tool bundles the same syntax checker as the hosted worker and returns the payload for the site form.

## 2026-12-15 — State a problem in toolkit 0.3.1

The published 0.3.0 wheel did not have the stating skill. Version 0.3.1 ships it and exposes
the `state-a-problem` MCP prompt. The earlier prompt name remains an alias. Skills live under
`.agents/skills/`, with `skills` as the repo alias. The plugin and wheel ship the contributor
directory. The installer copies it for Claude Code, Codex and Cursor and updates the Codex pin
when the existing entry matches its generated config.

## 2026-12-15 — Skills at the repository root

`skills/` is the source for both groups. `.agents/skills` points to it. The root plugin manifests
and the Python build read `skills/contributors/` directly. The Claude marketplace also names
that directory, so its default scan skips the maintainer skills.

## 2026-12-15 — Statement review and credit

The web form, signed CLI and toolkit accept opt-in for automatic statement review. The community
page shows statement quality and gives the author review feedback. Approved statements and published
Totum formalizations receive separate leaderboard credit. The Formalizer badge counts credited
publications.

## 2026-12-15 — Latest releases in the web guides

The site and agent guides install or upgrade totum and pol from PyPI. For local proof checks, pol
uses totum from the active Python environment. Hosted judges use the verifier commit recorded with
the check.

## 2026-12-16 — Toolkit 0.4.0: signed formalizations, no community routes

Breaking: the API dropped `/api/community/*` with no aliases, so 0.3.1 cannot propose. 0.4.0 (pol
2.0.0) uses only the new routes. `pol formalize` and `pol formalizations` send and read
formalizations signed with the person's key (answer-protocol.md 9.7 and 9.8); the MCP gains
`submit_formalization` (needs `confirm: true`), `my_formalizations`, `bounty_pools` and
`vote_counts`, and `draft_formalization` points at `submit_formalization`. `pol problems --query`
searches `/api/catalog?q=` on the server instead of the top 25 of `/ranked`. New read commands:
`pol bounties`, `pol votes`.

## 2026-12-16 — Toolkit 0.4.1: totum 0.6.0

The judges pin totum 0.6.0, so `data/totum-pin.json` is regenerated (214 library programs, 71 doc
pages, `f7e2dec`) and `check_claim` runs `uvx totum==0.6.0`. `draft_problem` says to keep the goal out of
the theorem until it is proved (totum's ADR 67). Released by pushing the tag `cli-v0.4.1`.

## 2026-12-20 — Definite integral goal rendering

The pinned goal sorts integrals by their displayed fields before antiderivative metadata.
A regression test changes one antiderivative by a constant and checks that the two statements
match. The formalization guide now describes the interval checks for roots and division.

## 2026-12-20 — Matching integral terms in open goals

The pinned goal combines terms that use the same displayed integral. Swapping antiderivative
constants now produces the same statement. The division and root tests pin the integrand,
parameter and bounds at the totum 0.8.0 release.

## 2026-12-20 — Check the local totum release

`check_claim` checks the installed totum version in the isolated Python process before it runs the
program. If the release differs from the judges’ pin, the tool reports the installed version and
gives the pinned install command.

The two reference pages (`what-it-can-check.md`, `totum-capabilities.md`) now name the 0.8.0 pin, `67643b7`,
and its 215 library programs. A toolkit test reads the pin snapshot, so moving the pin fails it until the pages follow.

## 2026-12-20 — Distinguish program exits from totum version errors

The runner writes a version-gate file when totum is missing or mismatched. A program exit with
status 78 follows the normal verdict path. A toolkit regression test covers a status 78 exit
without the runner file.

## 2026-12-20 — Merge main into the integral goals branch

Kept the integral rendering and regression notes alongside main’s notes on the local totum
version check.

## 2026-12-20 — PR 143 review follow-up

The formalization gate counts library calls used by the goal or its assumptions. Starter generation
reserves `stated` and handles tab indentation and returns that share a line with an assignment.
The motion examples now pass the publication checker, and toolkit search includes the names of
pinned programs that lack map entries. The sandbox smoke test uses a library-based goal with an
exact example. The alcohol worked program uses the reduced Michaelis–Menten fraction because
loading `catalysts` on Totum 0.10 checks a transitive simulation that exceeds the CPU budget.

## 2026-12-20 — PR 143 judge and maintainer instructions

The formalization checker uses exact angular momentum inputs for the pinned Landé factor law and
reports a clear error for symbolic inputs. The maintainer steps put the local Totum check before
proposal submission and use the returned proposal ID for `draft_formalization`. The program
field describes both forms of the published starter.

## 2026-12-20 — Merge integral goals into PR 143

Kept definite integral support from main and reserved both `integral` and `stated`
against model bindings.

## 2026-12-20 — Give the judge job time to check Totum 0.10

GitHub Actions stopped the judge job at 20 minutes during the formalization suite. The
job now has 35 minutes and prints each formalization test as it starts so the log shows
where the cold library checks spend their time. The test coverage and judge limits are unchanged.

## 2026-12-21 — Toolkit 0.4.2: totum 0.11.0

The pin moves to Totum 0.11.0 (tag `v0.11.0`, commit `f680444`), so `check_claim` and the judges run the
same release. The snapshot lists 310 library programs and the new `docs/specs/singular.md`. The
editor vocabulary gains `Field`, `field`, `emerges`, `first_order`, `handed_over` and `pulled_back`.
The judges and the toolkit import only `totum.cli`, `totum.certificates`, `totum.orbits`,
`totum.errors` and `totum.evidence`, all of which 0.11.0 still has, and 0.11.0 adds no certificate
step. Released by pushing the tag `cli-v0.4.2`.
