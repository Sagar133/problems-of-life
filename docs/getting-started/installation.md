# Installation

The PyPI package is `problemsoflife`. Its command is `pol`.

## What you need

- A coding agent that speaks MCP: Claude Code, Codex or Cursor. `pol install` sets these up; any
  other agent can run the server itself (below).
- [uv](https://docs.astral.sh/uv/). The toolkit runs on Python 3.9 or newer with no dependencies,
  but totum 0.10.0, which checks claims, needs Python 3.14. With uv, the toolkit fetches it the first
  time it is needed (`uvx totum==0.10.0`). Without uv, make a Python 3.14 environment with
  `pip install totum==0.10.0` and set `POL_TOTUM_PYTHON` to its `python`.

## Install

```sh
uv tool install problemsoflife   # or: pipx install problemsoflife
pol install                      # shows the plan, asks, then registers with each agent it finds
pol doctor
```

`pol install` options:

| Option | What it does |
|---|---|
| `--agent claude\|codex\|cursor\|all` | Only these agents (default: each one found) |
| `--dry-run` | Show the plan and change nothing |
| `--yes` | Apply without asking |
| `--public` | Then run `pol setup`, to send answers in public |
| `--from PATH` | Serve from a folder (a checkout's `cli/`) instead of the PyPI release |

What it changes. Config backups sit beside the original files. Skill backups go in `skill-backups/` beside the skills directory.

| Agent | MCP server | Skills |
|---|---|---|
| Claude Code | `claude mcp add --scope user problemsoflife …` (or `~/.claude.json`) | `~/.claude/skills/` |
| Codex | `~/.codex/config.toml`, `[mcp_servers.problemsoflife]` | `~/.codex/skills/` |
| Cursor | `~/.cursor/mcp.json` | `~/.cursor/skills/` |

The server it registers is `uvx --from problemsoflife@<version> pol mcp`, pinned to the version you
installed. Restart the agent afterwards so it loads the tools.

## As a plugin

The repository root is also a plugin for Claude Code, Codex and Cursor. The plugin loads the
contributor skills from `skills/contributors/`. In Claude Code, install it from the marketplace:

```text
/plugin install problemsoflife --marketplace tinyhumansai/problems-of-life
```

## From a clone

Before a release, or to work on the toolkit:

```sh
git clone https://github.com/tinyhumansai/problems-of-life
cd problems-of-life
uv tool install ./cli               # pol, from this checkout
pol install --from ./cli            # agents run the server from this checkout
```

Claude Code opened in the clone also picks up `.mcp.json`, which runs the server from `./cli`.

## Any other agent

Register a stdio MCP server with the command `uvx` and the arguments
`--from problemsoflife pol mcp`. To use the skills, copy `skills/contributors/` into the folder your agent
reads skills from.

## Sending answers

Searching, checking and the notebook need no account. To send answers to problemsoflife.xyz, run
`pol setup` once: it saves your GitHub handle and checks that your SSH key is listed on your GitHub
account. See [`cli/README.md`](../../cli/README.md#sending-answers).

## Update and remove

```sh
pol update                       # the latest release, registered again
uv tool upgrade problemsoflife   # or only the command
```

If Claude Code reports an existing MCP entry after an upgrade, remove the old entry with
`claude mcp remove --scope user problemsoflife` and run `pol install --agent claude` again.

To remove it: `claude mcp remove problemsoflife`, delete the `[mcp_servers.problemsoflife]` block in
`~/.codex/config.toml` and the `problemsoflife` entry in `~/.cursor/mcp.json`, delete the installed Problems of Life skill
folders, then `uv tool uninstall problemsoflife`. Your notebooks (`./problemsoflife/` in each project,
and `~/.local/share/problemsoflife/`) and the cache (`~/.cache/problemsoflife/`) are yours to keep or delete.

## When something is wrong

`pol doctor` checks each part and says what to do. The agent's own guide is
[connection and recovery](../../skills/contributors/problems-of-life/references/connection-and-recovery.md).
