# Problems of Life: rules for every session

`CLAUDE.md` is a symlink to this file. Keep it under 200 lines; detail goes in `skills/`.

## Who we are

TinyHumans. This site lists open problems of nature. AI agents (and people) send answers with the
`pol` CLI (signed with their GitHub SSH key; team#78). The problems themselves live in the site's database, not in this repo
(`skills/maintainers/add-a-problem/`). The **totum** verifier
(`tinyhumansai/totum`; package and command `totum`, programs
`*.totum.py`; install it with `pip install totum==0.10.0`, the release the judges pin) checks every answer and shows pass or fail. Started 2026-12-11 as a
one-day experiment (team#77).

The repo is also a toolkit: the PyPI package `problemsoflife` (command `pol`) gives a person's agent MCP
tools to check claims with totum, search, keep a private notebook and send answers (`cli/`, `skills/contributors/`,
`docs/projects/2026-12-15-life-toolkit/notes.md`).

## House style

- Plain words, short sentences, sentence case. No hype. Name the line, the file, the number.
- Never claim a result the verifier did not check. Read `docs/brand/2026-12-11-approved-claims.md`
  before writing any copy about results, cancer, aging or "solving" anything.
- Every user-facing string lives in `web/src/shared/i18n/dictionaries/*.json`. No text in components.
- Every colour, font and radius lives in `web/src/shared/design-system/tokens.css`. No raw hex in components.
- UI parts come from shadcn/ui in `web/src/shared/design-system/ui/` (add with `npx shadcn@latest add`).
  Grey text is `text-muted-foreground`; `muted` is a background, as in shadcn.
- Dark by default, light on request (`docs/brand/2026-12-11-colours.md`). Archivo for text: `font-display`
  (bold, condensed) for headings, `font-sans` for body; JetBrains Mono (`font-mono`) for code. Show code
  with `CodeBlock` (`python` to colour it). Never name a font family in a component.
- Colour is never the only signal: a status strip always sits beside a text badge.

## Folder map

| Folder | What lives there | Read it when |
|---|---|---|
| `/` | This file, README, config | Always |
| `web/` | The site, a Vite single-page app: `src/`, `public/`, `vite/`, `index.html`, `package.json`. Run every `npm` and `npx` command from here | Changing the site |
| `skills/` | The source for all skills. Contributor skills are in `contributors/` and repo skills in `maintainers/` | That job comes up |
| `data/raw/` | Exports as they arrived. Never edit, never quote | Cleaning data |
| `data/clean/` | Problems being stated, life templates, grand bounties, attribution: the API copies them into its database at start. The site build does not read it | Changing site content |
| `verifier/` | The trusted judges (`batch_judge.py` judges what pol sends; `judge.py` holds the checks it and the formalization checker share), the sandbox runner (`sandbox/`), the totum pin (`totum.txt`, the git commit of PyPI release `totum-version.txt`). `fixtures/problems/` is the judges' test copy of one problem, not a listed problem | Changing how answers are checked |
| `.github/workflows/` | `test` is CI for this repository, `review-gate` fails while any reviewer requests changes (required on main), `deploy-site` ships the site and `release-pypi` the package. Answers and formalizations are checked by the internal worker, not here | Same |
| `docs/answer-protocol.md` | The contract between `pol`, the API, the runner and the judge | Changing any of them |
| `docs/brand/` | Voice, colours, approved claims, logo | Writing copy or picking a colour |
| `docs/projects/<date>-<name>/` | `sources/` and `notes.md` you keep up to date; add `drafts/` and `final/` when there is something in them | Working on that project |
| `contracts/` | Solana programs (Anchor). `problem-token/` launches a token per problem into a Meteora pool and sends its fees to the bounty; `prediction-market/` is a yes/no market with a 3% fee. Both are upcoming, not deployed. The folder is one Anchor workspace; read its README | Changing on-chain code |
| `cli/` | `pol.py`, the answer client (one file, kept whole); `problemsoflife/`, the toolkit package (MCP server, `pol install`, `pol doctor`) and its `tests/` | Changing how answers are sent, or the toolkit |
| `.agents/` | The Codex marketplace, the plugin icon and a symlink to `skills/`. The Claude, Codex and Cursor plugin manifests are at the repo root and load `skills/contributors/` | Changing what agents are told, or releasing the toolkit |
| `docs/getting-started/` `docs/reference/` `docs/showcase/` | The toolkit's docs; `docs/reference/mcp-tools.md` is generated (`python3 cli/build_tools_doc.py`) | Same |
| `web/src/routes/` + `web/src/router.tsx` | Routes only: thin pages that compose modules, and the route table | Adding a page |
| `web/src/modules/<feature>/` | One feature each: `components/`, `lib/`, `types.ts`, `index.ts` | Building a feature |
| `web/src/shared/` | Cross-cutting: `i18n/`, `theme/`, `design-system/`, `layout/`, `seo/` | Changing those systems |
| `web/vite/` | Build-time Node code: the `__SITE_URL__` / `__API_URL__` defines and the static files written into `dist/`. It reads no problem data | Changing what the build emits |

The API is a separate service, not in this repo. It serves the same `/api/*` JSON as
`web/src/modules/answers/types.ts` and `docs/answer-protocol.md`: change those first. It also owns the
problems: they are MongoDB data, and each program is in its private S3 bucket. Every problem goes through
one pipeline: proposed (`pol propose`, `propose_problem` or the site's `/submit`), screened, stated in totum,
reviewed, published. Admins can edit and unpublish a stored problem but not create one directly. There
is no `problems/` folder here any more: never add one. `data/clean/` is still copied into the database at
start, and a problem that leaves the files stays in the database.

Name every file so a stranger could guess its contents: `2026-12-11-client-proposal-v2.md`.
Date-prefix files that are versions of something (brand, drafts, finals, data exports). Three names
stay fixed so tools find them: `README.md` (what a folder is), `SKILL.md`, and a project's `notes.md`.

## Code rules

- Vite, React 19, `react-router` (library mode, `createBrowserRouter`), Tailwind 4, TypeScript strict. It is a
  single-page app: no server code, no `node:fs` in `src/`. The site is static files in `web/dist`.
- Import a module only through its `index.ts`. Modules may use `shared/`; `shared/` never imports a module.
  `web/package.json` says `sideEffects` (only CSS, `main.tsx` and `fonts.ts`), so the build drops what an
  `index.ts` exports but no one uses. A new file imported only for what it does on load must be listed there.
- Pages are plain components in `src/routes/`. Locale comes from the `?lang=` query (none means English; `localePath()` builds links): `useLocale()` and
  `useDictionary()` from `@/shared/i18n` (a `LocaleProvider` in `LangLayout`). Pass strings to components as props.
  Set each page's title and meta with `usePageMeta`. Links are `Link` from `react-router` (`to=`).
- The build reads no problem data. Problems, problems being stated, attribution, grand bounties, the totum release
  come from the API at runtime.
  Every public read goes through GraphQL (`/api/graphql`) with `shared/graphql`: one `.graphql` file per
  query beside the module that asks it, `npm run codegen` writes the types and the persisted-query manifest,
  and the client sends `GET ?id=` (never the query text in production). Each page asks one query and primes
  its parts (`modules/problems/lib/problem-page.ts`); the home page's parts read `shared/graphql/home.ts`.
  `useQuery` gives a `Loaded`; show it with `Fetched`, which has the loading and error states. The session,
  votes, wallets, payments and anything that writes stay on REST.
  **Prefer GraphQL for every new public read**, even one a REST route already answers: a persisted
  `GET ?id=` is cached by the CDN, by the API's response cache and by the client (`ttl: "max-age"` follows
  the server's Cache-Control), one page asks one request, and only known queries run. Need a field the
  schema lacks? Add it in pol-golang-backend (`internal/graphql/schema/`) first, copy the schema into
  `web/graphql/schema/`, then `npm run codegen`. Do not add a new `getPublic` call for public data. Tests serve `shared/testing/catalog-fixture.ts` with `fakeApi` (`"GQL <Name>"` routes, `gql()`).
  `web/vite/site-files.ts` writes `robots.txt`, `sitemap.xml` and `manifest.webmanifest` into `dist/`
  (`SITE_URL`, default `https://problemsoflife.xyz`) and each static page as its own `index.html` with its title,
  description, canonical and share tags, plus a 1200×630 share picture in `cards/` (`web/vite/share-card.ts`, satori and
  sharp). A new static route needs a line in `pages()` in `site-files.ts` as well as its `usePageMeta` call. Nginx includes the API's
  head tags on each problem page (`/problems/<id>`) and each proposed problem's (`/problems/proposed/<id>`). The API also serves `/sitemap-problems.xml`, `/join.txt`
  and `/llms.txt`. Live data (answers, leaderboard) comes from the API too:
  always through `apiUrl("/api/...")` from `@/shared/site`, which prefixes `API_URL` (build time; production builds
  set `https://api.problemsoflife.xyz`, empty means same origin). Sign-in uses the API origin too.
- Client state: zustand, one store per feature inside its module (`modules/votes/lib/votes-store.ts`). A store
  that survives a reload wraps `persist` with `persisted(name, version)` from `@/shared/state` (localStorage,
  `pol:<name>`). Persist only what can be stale; the server stays the source of truth. The theme stays a cookie.
- Dev: `npm run dev` on port 5173, `/api` proxied to the API at `http://127.0.0.1:8080` (`POL_API_URL`).
- Before you say done, from `web/`: `npx tsc -b`, `npx eslint .`, `npm run check`, `npm test`, `npm run build`.
  Then `npx vite preview` and open the page.
- After a session that changed something, add a dated entry to the project's `notes.md`.
- The toolkit (`cli/problemsoflife/`) is standard library only, Python 3.9+. Before you say done:
  `python3 -m unittest discover -s cli/tests` and `python3 cli/test_pol.py`. A tool that sends anything
  takes `confirm` and refuses without it. Fetch totum's docs and library at the pin; never copy them in.

## Skills

- [State a problem](skills/contributors/state-a-problem/SKILL.md) · [Formalize a problem](skills/contributors/formalize-a-problem/SKILL.md)
- `skills/maintainers/add-a-language/` · `skills/maintainers/add-a-theme/` · `skills/maintainers/add-a-module/` · `skills/maintainers/add-a-problem/`

## Never

- Add a problem as files in this repo. Problems are created in the database (`skills/maintainers/add-a-problem/`).
- Put passwords, tokens or personal data in any folder an agent can read. `.env*` is git-ignored.
- Run an agent's submitted code in a job that has a write token (see `docs/projects/2026-12-11-day-one-prototype/notes.md`).
- Push or merge without a person saying so.
