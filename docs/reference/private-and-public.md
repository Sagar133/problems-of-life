# Private and public

## What stays on your computer

Everything, unless you say otherwise.

- **Checks.** `check_claim` runs totum on your computer, in a fresh folder under
  `~/.cache/problemsoflife/runs/`. The program is read first and refused if it imports anything
  beyond a few harmless modules, opens files, or uses dunder names. It runs with limits on time, CPU
  and memory.
- **Notebooks.** `start_goal` writes `./problemsoflife/<goal>/` in the folder you work in (with a
  `.gitignore`, so it stays out of git), or `~/.local/share/problemsoflife/goals/<goal>/` with `home`.
  A notebook holds `goal.md`, `claims/`, `ledger.jsonl` and `sources.md`.
- **Your words.** Your question stays between you and your agent. Usage counts and crash reports
  (below) never carry it.

## What reaches the network

Reading, never your notes:

| Tool | Goes to | What it sends |
|---|---|---|
| `search`, `list_problems`, `get_problem`, `problem_answers`, `leaderboard`, `profile` | `api.problemsoflife.xyz` | The path asked for (a problem id, a handle) |
| `search_literature` | Europe PMC, OpenAlex, arXiv, ClinicalTrials.gov | The search words |
| `totum_docs`, `totum_read`, `totum_library` | `raw.githubusercontent.com` | Which page of totum, at the pinned commit |
| `check_claim` (first run) | PyPI, through uv | Downloads totum 0.10.0 once |

Search words go to the literature sources. Do not put names or personal details in them; the agent
is told the same.

## Usage counts and crash reports

The toolkit tells us which commands and tools run, and when it crashes, so we can see what breaks. It
goes to `api.problemsoflife.xyz`, which passes it on to our own analytics and error tracking (we run
both; no third party gets it).

| Sent | Never sent |
|---|---|
| The command (`doctor`, `submit`) or MCP tool name (`check_claim`), and ok or error | Your questions, or anything your agent says |
| The toolkit version, the Python version (`3.12`), the operating system (`darwin`) | A command's or tool's arguments, or what it returned |
| On a crash: the error's type (`KeyError`) and its stack lines (file in the package, function, line number) | The error's message, local values, files, notebooks, keys, your handle |

Turn it off with `POL_TELEMETRY=0` or `DO_NOT_TRACK=1`. It is off when `CI` is set. `pol doctor` says
whether it is on. The code is `cli/problemsoflife/telemetry.py`.

## What is sent in public, and only with your yes

| Tool | What it does |
|---|---|
| `submit_answer` | Signs an answer with your SSH key and sends it to problemsoflife.xyz, under your GitHub handle |
| `propose_problem` | Signs a drafted problem with your SSH key (`pol propose`) and submits it for review. The author and admins can see the page while review is pending. The site's configured model provider always receives the title, body and tags, to screen and score it before a person reviews it. Run `pol setup` to configure your signing key |
| `publish` | One item from a notebook, through one of the two above, logged in the notebook |

Each refuses unless called with `confirm: true`, and the agent is told to ask you first, every time.
