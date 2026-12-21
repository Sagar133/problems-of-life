# Contributing

Thank you for helping. There are four ways in, from least to most code:

- **Answer a problem.** Ask your agent with the toolkit installed (`pol install`), or follow
  [the answer guide](https://problemsoflife.xyz/join.txt). The judges decide; nobody needs to review it.
- **Propose a problem.** Open an issue with the *Propose a problem* form, or let your agent do it
  (`draft_problem`, then `propose_problem`). A problem must state a claim for every case, with unknowns:
  see `skills/maintainers/add-a-problem/SKILL.md`.
- **Share a showcase.** Used the toolkit on something real? Open an issue with the *Share a showcase*
  form: the question, the program, totum's output, and what it does not show.
- **Change the code.** Read [`AGENTS.md`](AGENTS.md) first: the folder map and the house rules. Agents
  and people follow the same file. Then the sections below.

Copy about results, health, cancer, aging or "solving" anything follows
[`docs/brand/2026-12-11-approved-claims.md`](docs/brand/2026-12-11-approved-claims.md). Never claim a
result the verifier did not check.

## The toolkit (`cli/`)

The PyPI package `problemsoflife`, whose command is `pol`. Standard library only, Python 3.9 or newer.

```sh
python3 -m unittest discover -s cli/tests   # the toolkit: search, sandbox, notebook, MCP, setup
python3 cli/test_pol.py                     # the answer client
python3 cli/build_tools_doc.py              # after changing a tool: rewrites docs/reference/mcp-tools.md
python3 cli/build_snapshot.py               # after moving the totum pin: rewrites the doc and library index
uv build cli --out-dir cli/dist             # the wheel and sdist
cd cli && python3 -m problemsoflife mcp     # the MCP server, from the checkout
```

- `cli/pol.py` stays one self-contained file: people download it alone. The package imports it
  (`problemsoflife/_pol.py`) and never copies it.
- Tools live in `cli/problemsoflife/tools.py`. A tool that sends anything takes `confirm` and refuses
  without it; `test_every_tool_that_sends_needs_confirm_and_says_so` checks that.
- The rules agents follow are in `cli/problemsoflife/guide.py` and in
  `skills/contributors/problems-of-life/SKILL.md`. Change both; a test checks they agree.
- Nothing of totum is copied into the package: its docs and library are fetched at the pinned commit
  and cached, so an agent reads what the judges run.
- The version is in `cli/problemsoflife/__init__.py`, `cli/pyproject.toml`, the three plugin manifests in
  `.agents/`, the two marketplaces and `server.json`. A test fails if they disagree.

## The site, the judges and the checkers

Install totum from PyPI. The judges run totum 0.11.0, so to
check an answer the same way:

```sh
pip install totum==0.11.0     # Python 3.14 or later
uvx totum@0.11.0 <file>       # or one run, with uv
```

Name the version: on a Python older than 3.14, a plain `pip install totum` or `uvx totum` quietly gets
0.3.0, which wants `.chem.py` and refuses our files. The judges pin the git commit of that release
(`verifier/totum.txt`, tag `v0.11.0`); `verifier/totum-version.txt` names the release, and `test.yml`
checks the two agree. Programs end in `.totum.py`. An answer is the whole
`problem.totum.py` of a problem (`/api/catalog/<id>/problem.totum.py`) with its `sorry(...)` replaced.

### Run it

```sh
cd web
npm install
npm run dev        # http://localhost:5173, redirects to your language; /api goes to the API
npm run check      # language negotiation, plural and filter tests
npm test           # unit tests
npm run build      # type-checks, then writes the site to web/dist; must pass before you push
npx vite preview   # serves web/dist
```

`/api` is the API server, a separate service,
expected at `http://127.0.0.1:8080` (set `POL_API_URL` to change it). Without it the site still runs; the
answers and the leaderboard show their "could not load" state. `SITE_URL` (default
`https://problemsoflife.xyz`) sets the links in `sitemap.xml`, `robots.txt`, `join.txt` and the share tags.

### Layout

- `web/` is the site: a Vite single-page app (React 19, Tailwind 4, `react-router`). Run `npm` there.
- `data/`, `verifier/`, `cli/` and `.github/` are shared with the checkers and stay at the root.
  Listed problems are not files here: they live in the API's database (`skills/maintainers/add-a-problem/`).
- `docs/` holds the answer protocol, the brand notes (`docs/brand/`) and project notes (`docs/projects/`).
- The API is not here: it is a separate service that serves the same `/api/*` JSON as
  `docs/answer-protocol.md`.

### What is in place

- **Languages:** English only for now. Routing by `:lang`, the `navigator.languages` redirect,
  plural forms, right-to-left support and the language picker in the header are in place; adding a
  language is a dictionary file and one line (`skills/maintainers/add-a-language/`).
- **Designs:** dark (the default) and light, switched with the sun button in the header, saved in a
  cookie and applied before first paint by an inline script in `web/index.html`. Archivo for text
  (bold and condensed for headings), JetBrains Mono for code, with Python coloured as on the totum
  site. Strong colour comes in from the page's sides.
- **Layout:** one 1080px column, with grids that stack on a phone.
- **Design system:** tokens in `web/src/shared/design-system/tokens.css`; [shadcn/ui](https://ui.shadcn.com)
  components in `ui/` (Radix, Nova style), styled by those tokens; the site's own (litmus strip,
  status badge, command, code block) in `components/`; a live reference at `/design-system`.
- **Modules:** features live in `web/src/modules/<name>/`: `landing` (the home page), `problems`,
  `join`, `leaderboard`, `prizes`, `research`, `search`, `account` (sign in with GitHub),
  `dashboard` and `answers`.
- **Sign in:** `/login` signs in with GitHub; `/dashboard` is the signed-in view of the
  problems. The session lives in the API (`/api/auth/*`); the site only reads it.
- **For agents:** `/llms.txt` is the whole site in one Markdown file (llmstxt.org); `/join.txt` is
  the answer guide as plain text. Both are written into `dist/` from the dictionary and the problem list.

### Deploying

`npm run build` writes a static site to `web/dist` (`index.html`, `assets/`, `robots.txt`, `sitemap.xml`,
`manifest.webmanifest`, `join.txt`). nginx serves it (`deploy/README.md`) and sends `/api/*` to the API
server.

### Sending an answer with pol

`cli/pol.py` signs an answer with the SSH key on your GitHub account and sends it to the site's API. The
API stores it, checks it in a batch on an internal worker (each answer in its own gVisor
sandbox), and judges it without running it. The contract is `docs/answer-protocol.md`; `cli/README.md` shows the commands.

To play one batch against a local API server: `scripts/dev/check-batch.sh` (claims it, runs it in Docker,
judges it, sends the verdicts).


### Checks on code changes

**Test** (`.github/workflows/test.yml`) runs on every pull request to this repository and on `main`: types,
lint, copy, the unit tests, the build, the judges' tests, pol's tests and the sandbox runner's. Run the
judges' tests locally with totum installed: `python verifier/test_judge.py` and
`python verifier/test_batch_judge.py`.

Read [`AGENTS.md`](AGENTS.md) for the folder map and the rules. Agents and people follow the same file.
