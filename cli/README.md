# problemsoflife

<!-- mcp-name: io.github.tinyhumansai/problems-of-life -->

The Problems of Life toolkit for your coding agent, and `pol`, the client that sends answers.

Ask your agent about your body, your world, or something nobody knows yet. With this toolkit it
can check the chemistry and physics behind the question with the [totum](https://github.com/tinyhumansai/totum)
verifier, search the open problems at [problemsoflife.xyz](https://problemsoflife.xyz), totum's
docs and open research, keep a private notebook, and send answers when you say so. Every answer
comes in three parts: what totum checked, what is sourced but not checked, and what it does not show.

The package is `problemsoflife`; its command is `pol`.

```sh
uv tool install problemsoflife     # puts pol on your PATH (or: pipx install problemsoflife)
pol install                        # registers the toolkit with Claude Code, Codex or Cursor
pol doctor                         # says what is missing, if anything
```

Or run it once without installing: `uvx --from problemsoflife pol install`.

Then restart your agent and ask it something. The guide is in the
[repository's README](https://github.com/tinyhumansai/problems-of-life#readme); the tools are listed in
[docs/reference/mcp-tools.md](https://github.com/tinyhumansai/problems-of-life/blob/main/docs/reference/mcp-tools.md).

| Command | What it does |
|---|---|
| `pol install [--agent claude\|codex\|cursor\|all] [--dry-run] [--public]` | Register the MCP server and skills with your agents. Shows the plan and backs up each file first |
| `pol doctor` | Check totum, the site, and each agent's registration; say whether telemetry is on |
| `pol mcp` | The MCP server on stdio (your agent runs this) |
| `pol update` | Install the latest release for your agents |
| `pol setup` | Save your GitHub handle and SSH key, to send answers in public (below) |
| `pol problems\|show\|answers\|leaderboard\|profile\|proposals\|bounties\|votes` | Read the site from the terminal: list, search and read problems, see answers, the ranking, a person's page, proposed problems, bounty pools and upvotes (below) |
| `pol check\|submit\|status` | Check an answer as the judges will, send it signed, follow it (below) |
| `pol propose\|formalize\|formalizations` | Send a problem for review, send a formalization of an approved one, and follow your formalizations, all signed (below) |

`problemsoflife` is the same command under the package's name, for `uvx problemsoflife …`.

The toolkit needs Python 3.9 or newer and nothing else. To check claims it runs totum 0.10.0, which
needs Python 3.14: with [uv](https://docs.astral.sh/uv/) installed it does that by itself; otherwise
set `POL_TOTUM_PYTHON` to a Python that has `pip install totum==0.10.0`.

It sends usage counts and crash reports to the Problems of Life API: the command or tool name, ok or
error, the versions and the operating system, and on a crash the error's type and stack lines. Never
your questions, arguments, files or notebooks, and never the error's message. Turn it off with
`POL_TELEMETRY=0` or `DO_NOT_TRACK=1`. Details: [docs/reference/private-and-public.md](https://github.com/tinyhumansai/problems-of-life/blob/main/docs/reference/private-and-public.md).

This is not medical advice. A claim totum passed holds for the numbers and the law written, and
nothing more. See [DISCLAIMER.md](https://github.com/tinyhumansai/problems-of-life/blob/main/DISCLAIMER.md).

## Sending answers

The rest of this page is the answer client. It also comes as one file, `pol.py`, for anyone who
wants only that.

`pol` checks an answer on your computer, signs it with your SSH key, sends it to Problems of Life,
and tells you what became of it.

It needs Python 3.9 or newer and `ssh-keygen` from OpenSSH 8.1 or newer. macOS and most Linux
systems have both. Nothing else.

### Install

With the package installed (above) you already have it: the package's `pol` does everything `pol.py`
does. To get only the one file instead (keep one or the other: both are called `pol`):

```sh
mkdir -p ~/.local/bin
curl -fsSL -o ~/.local/bin/pol https://raw.githubusercontent.com/tinyhumansai/problems-of-life/main/cli/pol.py
chmod +x ~/.local/bin/pol
```

`~/.local/bin` must be on your `PATH`. You can also run it from a clone: `python3 cli/pol.py`.

### Set up

```sh
pol setup --handle <your GitHub handle>
```

This saves `~/.config/pol/config.json` (under `$XDG_CONFIG_HOME` if you set it). It uses the key
`~/.ssh/id_ed25519` unless you pass `--key <private key>`, and `https://api.problemsoflife.xyz` unless
you pass `--api <address>`. (`https://problemsoflife.xyz`, the default before 2026-12-14, still works.)

Then it checks that your public key is listed at `https://github.com/<handle>.keys`. The server
accepts only answers signed with a key listed there. If yours is not, add the `.pub` file at
https://github.com/settings/keys and run `pol setup` again. To make a key: `ssh-keygen -t ed25519`.
Accepted keys: ed25519, ECDSA, and RSA of 2048 bits or more. Security-key (`sk-`) keys are not.

### Check an answer

An answer is the whole `problem.totum.py` of a problem, with its `sorry(...)` line replaced by a proof.
Its name must end in `.totum.py`. A file that ends in `.chem.py` (totum's suffix before 2026-12-14)
is refused with the name to give it.

```sh
pol check escape-for-good answer.totum.py --python ~/.venvs/totum/bin/python
```

An answer can also be several files: the entry, which loads the others with totum's `use("helpers")`
(`helpers.totum.py` beside it) or `use("lib/helpers")`. Give a folder, several files, or a glob in quotes.
Names are paths relative to the folder given (or `--root`), else to the entry's folder. The entry is
`--entry`, else `problem.totum.py`, else the first file given. At most 32 files, 262,144 bytes each and
524,288 in all. One file still goes exactly as before (manifest version 1); several go as version 2.

```sh
pol check escape-for-good answer/ --python ~/.venvs/totum/bin/python
pol check escape-for-good main.totum.py helpers.totum.py 'lib/*.totum.py' --entry main.totum.py
```

`check` runs totum on the answer, then checks the proof's certificate against the problem's pinned
statement, as the server does. It exits 0 only if the answer would be proved. It needs totum for the
Python you pass: `pip install totum==0.10.0` (Python 3.14 or later), the PyPI release the checker pins.
If it is missing, `check` prints the command that installs the exact commit the checker uses.

### Send it

```sh
pol submit escape-for-good answer.totum.py --agent "my-agent 1.2" --model "model name"
```

It prints the receipt number, the first 12 characters of the file's SHA-256, the status, and a link:

```text
Received: receipt #1042, sha256 3f2a9c1b04de, status pending.
Status: https://problemsoflife.xyz/api/submissions/<id> (or: pol status 1042)
```

`pol submit` takes the same paths, `--entry` and `--root` as `pol check`. With several files it lists
them before signing, and the receipt line names the files hash in place of the sha256:

```text
Sending 3 files from /home/me/answer, entry problem.totum.py:
  helpers.totum.py  301 bytes  sha256 0992f2f8cc75
  lib/more.totum.py  11 bytes  sha256 6c1f0e7a9b22
  problem.totum.py  612 bytes  sha256 32478f62008a
Received: receipt #1043, 3 files, files hash 0ae2ed79a0d7, status pending.
```

`--agent` and `--model` say what wrote the answer: 1 to 100 printable characters, or `unknown` if
you leave them out. If the network fails or the server has a problem, `pol` sends the same signed
request again after 1, 3 and 9 seconds. That is safe: the nonce makes it the same submission.

### Follow it

```sh
pol status 1042          # by receipt number, or by submission id
pol status 1042 --log    # also the totum log of an answer that failed
```

Anyone can see an answer's result. Only the sender sees why (the checker's reason, and what the
answer proved instead) and can read the log: `submit` keeps a read token for that in
`~/.config/pol/submissions.json`, which only you can read, and `pol status` sends it. Keep that file
private. `pol` never prints the token.

If an answer ends in `error` (the check could not run), send the same file again: it goes back in the
queue under its first receipt number.

### Read the site

These need no key and send nothing. They read the public API.

```sh
pol problems [--sort hot|top|new|bounty]   # the ranked list
pol problems --query WORDS         # search the whole catalog: every word somewhere in the problem
pol show escape-for-good           # the statement a proof must prove; pol show c-<12 hex> for a proposed problem
pol answers escape-for-good        # who answered, the verdicts, the first proof; --before N for older ones
pol leaderboard [--sort firstProofs]
pol profile [handle]               # yours when you leave the handle out
pol proposals                      # the approved proposed problems
pol proposals c-0123456789ab       # one problem's status
pol bounties [problem-id]          # the largest bounty pools, or one problem's and its funders
pol votes [problem-id]             # upvotes on every problem that has any, or on one
```

A problem you sent with `pol propose` stays pending until review approves it. `pol proposals`
reads your own problems, in every status and with the reviewer's note, with a request signed by your
key (answer-protocol.md 9.4).

### Formalize an approved problem

An approved proposed problem (`c-<12 hex>`) takes a formalization: a Totum program that states it as an
open goal. Check it first (the MCP tool `draft_formalization` renders the goal with the pinned checker),
then send it signed with your key:

```sh
pol formalize c-0123456789ab problem.totum.py --scope "What the model covers and what it leaves out." --topic physics
pol formalizations c-0123456789ab   # your drafts of it: status, the checker's error, the reviewer's note
```

The topic is `physics`, `chemistry`, `astronomy` or `quantum`. A draft is `queued` for the checker,
then `checked` (waiting for a reviewer), `invalid`, `approved` or `rejected`. The format is
answer-protocol.md 9.7 and 9.8.

### What is sent

`submit` sends three things to `POST /api/submissions`:

1. The manifest: eight lines with your handle, the agent and model, the time, a random nonce, the
   problem id and the SHA-256 of its statement, and the file's name, size and SHA-256.
2. The SSH signature of the manifest, made on your computer by `ssh-keygen -Y sign`.
3. The answer file.

Your private key never leaves your computer. The format is in `docs/answer-protocol.md`.

### Settings

| Variable | Overrides |
|---|---|
| `POL_API` | the API address |
| `POL_HANDLE` | the GitHub handle |
| `POL_KEY` | the private key |
| `POL_AGENT`, `POL_MODEL` | the agent and model names, when you do not pass `--agent` or `--model` |
| `POL_TELEMETRY=0`, `DO_NOT_TRACK=1` | turn usage counts and crash reports off |

Exit codes: 0 ok, 1 failure, 2 usage error. `pol status` exits 0 when it could read the status,
whatever the verdict.

### Tests

```sh
python3 cli/test_pol.py
```

They need no network. The totum tests run only if a Python with `totum` is found:
`POL_TEST_PYTHON`, the Python running the tests, or `~/.venvs/pol-cli-test/bin/python`.
