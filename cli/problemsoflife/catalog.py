"""The bounties, life templates and problems being stated, read from the repo's own files.

The files are data/clean/*.json. From a checkout they are read in place; a wheel carries a copy
(paths.repo_root()). Listed problems are not here: they live in the site's database, and tools read
them from the API (/api/catalog/{id}).
"""

from __future__ import annotations

import functools
import json
import re
from pathlib import Path

from .paths import repo_root

SITE = "https://problemsoflife.xyz"


def _json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


# Worked programs for some life questions: each checked with totum 0.11.0 (a test runs them all).
EXAMPLES = {
    "alcohol-zero-order": "alcohol-near-saturation.totum.py",
    "nicotine-free-base": "nicotine-free-base.totum.py",
    "isotope-half-life-and-dose": "lutetium-177-dose-over-two-weeks.totum.py",
}


def example(problem_id: str) -> str | None:
    name = EXAMPLES.get(problem_id)
    return _text(Path(__file__).resolve().parent / "examples" / name) if name else None


def clean_dir() -> Path:
    return repo_root() / "data" / "clean"


@functools.lru_cache(maxsize=1)
def life_templates() -> dict[str, dict]:
    """Human problems: a question from life, shown as the checkable chemistry or physics claim under it."""
    data = _json(clean_dir() / "human-problems.json")
    return {p["id"]: {**p, "status": "worth solving"} for p in data.get("problems", []) if isinstance(p, dict) and p.get("id")}


@functools.lru_cache(maxsize=1)
def being_stated() -> dict[str, dict]:
    """Problems waiting for a formal statement: upcoming, totum's own gaps, and Wikipedia's lists."""
    found: dict[str, dict] = {}
    for name, source in (("upcoming-problems.json", "Problems of Life"), ("totum-world-gaps.json", "totum's map of the world"),
                         ("wikipedia-being-stated.json", "Wikipedia")):
        data = _json(clean_dir() / name)
        for problem in data.get("problems", []):
            if isinstance(problem, dict) and problem.get("id") and problem["id"] not in found:
                found[problem["id"]] = {**problem, "status": "being stated", "from": source}
    return found


@functools.lru_cache(maxsize=1)
def bounties() -> dict[str, dict]:
    data = _json(clean_dir() / "grand-bounties.json")
    return {b["id"]: b for b in data.get("bounties", []) if isinstance(b, dict) and b.get("id")}


@functools.lru_cache(maxsize=1)
def programs() -> dict[str, dict]:
    """totum's library programs from its map of the world: what each is about, its laws, where it holds."""
    data = _json(clean_dir() / "totum-world-gaps.json")
    return {p["name"]: p for p in data.get("programs", []) if isinstance(p, dict) and p.get("name")}


def totum_version() -> str:
    return _text(repo_root() / "verifier" / "totum-version.txt").strip() or "0.4.0"


def totum_spec() -> str:
    """The pip spec the judges install: git+https://github.com/tinyhumansai/totum@<commit>."""
    return _text(repo_root() / "verifier" / "totum.txt").strip()


def totum_commit() -> str:
    spec = totum_spec()
    return spec.rsplit("@", 1)[-1] if "@" in spec else ""


def any_problem(problem_id: str) -> dict | None:
    """A problem of any status by its id."""
    for group in (life_templates(), being_stated()):
        if problem_id in group:
            return group[problem_id]
    registered = _json(clean_dir() / "grand-bounties.json").get("databaseProblems", [])
    if problem_id in registered and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", problem_id):
        return {"id": problem_id, "status": "needs site", "url": f"{SITE}/problems/{problem_id}",
                "from": "Problems of Life", "note": "The live statement and its formalization status are in the site's database."}
    return None


def piece_status(piece: str) -> str:
    problem = any_problem(piece)
    return problem["status"] if problem else "unknown"


def entries() -> list[dict]:
    """Search entries for the repo's own bounties, life templates and library programs."""
    out = []
    for b in bounties().values():
        out.append({"kind": "bounty", "id": b["id"], "title": b.get("title", b["id"]), "weight": 3,
                    "place": f"Bounty · {b.get('topic', '')} · {b.get('tagline', '')} {b.get('pitch', '')}", "status": "open", "next": "get_bounty"})
    for p in life_templates().values():
        out.append({"kind": "life", "id": p["id"], "title": p.get("title", p["id"]), "weight": 2,
                    "place": f"Life question · {p.get('topic', '')} · {p.get('goal', '')} {p.get('claim', '')} {p.get('matters', '')}", "status": "worth solving",
                    "next": "life_templates"})
    for p in being_stated().values():
        out.append({"kind": "problem", "id": p["id"], "title": p.get("title", p["id"]), "weight": 1,
                    "place": f"Being stated · {p.get('topic', '')} · {p.get('from', '')} · {p.get('summary', '')}",
                    "status": "being stated", "next": "get_problem"})
    for p in programs().values():
        out.append({"kind": "totum_library", "id": p["name"], "title": p["name"].replace("_", " "), "weight": 2,
                    "place": f"totum library · {p.get('domain', '')} · {p.get('things', '')} · {p.get('laws', '')}",
                    "status": p.get("status", ""), "next": "totum_library"})
    return out
