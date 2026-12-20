"""Every tool the MCP server offers: its name, what it does, its input, and the function behind it.

Each result is a JSON object. Results that make or report a claim carry three fields, so an agent can
never mix them up: `checked` (what totum passed), `not_checked` (what was read or said, unchecked) and
`does_not_show` (what even a pass would not show). Only the tools marked open-world send anything off
this computer that the person wrote, and each of those needs confirm: true.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path
from typing import Callable

from . import catalog, literature, net, notebook, sandbox, search, totum_docs
from ._pol import pol

TOOLS: list[dict] = []
THEOREM_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,79}")


def tool(name: str, title: str, description: str, properties: dict, required: list[str] | None = None, *,
         read_only: bool = True, open_world: bool = False, destructive: bool = False, network: bool = False):
    """Register a tool."""
    def wrap(handler: Callable[..., dict]):
        TOOLS.append({
            "name": name, "title": title, "description": description,
            "inputSchema": {"type": "object", "properties": properties, "required": required or [], "additionalProperties": False},
            "annotations": {"title": title, "readOnlyHint": read_only, "destructiveHint": destructive,
                            "idempotentHint": read_only, "openWorldHint": open_world or network},
            "handler": handler, "sends": open_world,
        })
        return handler
    return wrap


def by_name(name: str) -> dict | None:
    return next((t for t in TOOLS if t["name"] == name), None)


S = {"type": "string"}
PATHS = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 64,
         "description": "Paths: files, folders (every *.totum.py under them) or globs"}
N = {"type": "integer", "minimum": 1, "maximum": 50}
B = {"type": "boolean"}


def limits(result: dict, checked=None, not_checked=None, does_not_show: str = "") -> dict:
    result.setdefault("checked", checked or [])
    result.setdefault("not_checked", not_checked or [])
    result.setdefault("does_not_show", does_not_show)
    return result


# --- Search. ---

SCOPES = ["problems", "bounties", "life", "totum_docs", "totum_library", "proposed", "people", "notebook"]
KIND_SCOPE = {"problem": "problems", "bounty": "bounties", "life": "life", "totum_docs": "totum_docs",
              "totum_library": "totum_library", "proposed": "proposed", "person": "people", "notebook": "notebook"}


def _live_problem_entries(query: str, most: int, trouble: dict) -> list[dict]:
    try:
        data = net.api_get("/api/catalog", q=query, limit=most)
    except net.Offline as error:
        trouble["problems"] = str(error)
        return []
    return [{"kind": "problem", "id": p["id"], "title": p["title"], "place": p.get("summary") or "",
             "status": p.get("state"), "next": "get_problem"} for p in data.get("items", [])]


def _online_entries(scopes: set[str], trouble: dict) -> list[dict]:
    out = []
    if "proposed" in scopes:
        try:
            for p in net.api_get("/api/problems/proposed").get("problems", []):
                out.append({"kind": "proposed", "id": p.get("id", ""), "title": p.get("title", ""), "weight": 2,
                            "place": f"Proposed problem · {p.get('topic', '')} · {p.get('status', '')} · {p.get('summary', '')}",
                            "status": p.get("status", "proposed"), "next": "get_problem"})
        except net.Offline as error:
            trouble["proposed"] = str(error)
    if "people" in scopes:
        try:
            for row in net.api_get("/api/leaderboard").get("rows", []):
                handle = row.get("handle") or ""
                out.append({"kind": "person", "id": handle, "title": handle, "weight": 1,
                            "place": f"Person · rank {row.get('rank', '')} · {row.get('points', '')} points",
                            "status": "", "next": "profile"})
        except net.Offline as error:
            trouble["people"] = str(error)
    return out


@tool("search", "Search everything",
      "Search Problems of Life in one go: listed problems and those still being stated (from our list, totum's map of "
      "what is missing, and Wikipedia's unsolved problems), the grand bounties (cancer, a new drug, fusion…), the life "
      "questions, totum's documentation and library, proposed problems, people, and your private notebooks. Plain "
      "questions work: if no entry holds every word, the closest matches come back. Each hit names the tool to call next.",
      {"query": S, "scopes": {"type": "array", "items": {"enum": SCOPES}, "description": f"Any of {SCOPES}. Default: all."}, "most": N},
      ["query"], network=True)
def t_search(query: str, scopes: list[str] | None = None, most: int = 15) -> dict:
    chosen = set(scopes or SCOPES)
    trouble: dict = {}
    entries = [e for e in catalog.entries() if KIND_SCOPE.get(e["kind"]) in chosen - {"problems"}]
    if "totum_library" in chosen:
        mapped = catalog.programs()
        entries.extend(
            {"kind": "totum_library", "id": name, "title": name.replace("_", " "), "weight": 2,
             "place": "totum library", "status": "", "next": "totum_library"}
            for name in totum_docs.pin().get("library", {}) if name not in mapped
        )
    if "totum_docs" in chosen:
        docs, failed = totum_docs.entries()
        entries += docs
        if failed:
            trouble["totum_docs"] = f"{len(failed)} pages could not be fetched (offline?)"
    if "notebook" in chosen:
        entries += notebook.search_entries()
    entries += _online_entries(chosen, trouble)
    hits, how = search.find(entries, query, most), "every word"
    if not hits:
        hits, how = search.loose(entries, query, most), "most words"
    if "problems" in chosen:
        hits = (_live_problem_entries(query, most, trouble) + hits)[:most]
    result = {"query": query, "matched": how, "hits": [{k: e.get(k) for k in ("kind", "id", "title", "status", "next")}
                                                       | {"about": e.get("place", "")[:240]} for e in hits]}
    if trouble:
        result["unavailable"] = trouble
    return result


@tool("search_literature", "Search papers and trials",
      "Search open research: Europe PMC (holds PubMed), OpenAlex, arXiv preprints and ClinicalTrials.gov. No key needed. "
      "Everything here is sourced, not checked: report it as what its authors say, never as fact the verifier checked.",
      {"query": S, "sources": {"type": "array", "items": {"enum": list(literature.SOURCES)}}, "most": {"type": "integer", "minimum": 1, "maximum": 20}},
      ["query"], network=True)
def t_search_literature(query: str, sources: list[str] | None = None, most: int = 5) -> dict:
    return literature.search(query, sources, most)


# --- totum: docs, library, checking. ---

@tool("totum_docs", "Search totum's docs",
      "Search totum's documentation at the release the judges pin: the tour, the language, its vocabulary, claims, "
      "numbers and units, laws, limits, proofs for every case, sorry, certificates, and the map of the world. Use it "
      "before writing a program, and whenever totum names an error you do not understand.",
      {"query": S, "most": N}, ["query"], network=True)
def t_totum_docs(query: str, most: int = 10) -> dict:
    result = totum_docs.search(query, most)
    if not result["hits"]:
        found, _ = totum_docs.entries()
        result["hits"] = [totum_docs._hit(h) for h in search.loose(found, query, most)]
        result["matched"] = "most words"
    return result


@tool("totum_read", "Read a totum doc page",
      "Read one page of totum's docs, or one section with `page#anchor` (from totum_docs). Example: docs/learn.md, "
      "docs/specs/language/vocabulary.md, docs/specs/every-case.md#lasts.",
      {"ref": S, "max_chars": {"type": "integer", "minimum": 500, "maximum": 80000}}, ["ref"], network=True)
def t_totum_read(ref: str, max_chars: int = 20000) -> dict:
    return totum_docs.read(ref, max_chars)


@tool("totum_library", "Read a totum library program",
      "One program of totum's library (192 of them, from quarks to the universe): its line on the map of the world "
      "(what it is about, its laws, where they hold) and its source. A program of yours reaches it with use(\"name\").",
      {"program": S}, ["program"], network=True)
def t_totum_library(program: str) -> dict:
    return totum_docs.library(program)


@tool("find_laws", "Find the laws a question needs",
      "Which of totum's library programs bear on a question, from totum's map of the world: what each is about, its "
      "laws, and where they hold (holdsWhen). Start here to turn a question into a claim totum can check.",
      {"question": S, "most": N}, ["question"])
def t_find_laws(question: str, most: int = 8) -> dict:
    programs = [e for e in catalog.entries() if e["kind"] == "totum_library"]
    hits = search.find(programs, question, most) or search.loose(programs, question, most)
    # A life question that matches names the programs it needs: those come first.
    life = [e for e in catalog.entries() if e["kind"] == "life"]
    named = [n for t in search.loose(life, question, 1) for n in catalog.life_templates()[t["id"]].get("programs", [])]
    order = list(dict.fromkeys([n for n in named if n in catalog.programs()] + [h["id"] for h in hits]))[:most]
    rows = [catalog.programs()[name] for name in order]
    return {"question": question, "programs": [{"use": f'use("{r["name"]}")', **{k: r.get(k) for k in
            ("name", "domain", "things", "laws", "holdsWhen", "status")}} for r in rows],
            "note": "A law holds only inside its range (holdsWhen). Outside it totum refuses, rather than guess."}


@tool("check_claim", "Check a claim with totum",
      "Run a totum program (a *.totum.py, as text) on this computer with the totum release the judges pin, and say what "
      "it showed: passed, failed (each false claim with its line), unfinished (steps resting on sorry), refused (the "
      "program asked for something a claim never needs: imports, files, dunders), or could_not_run. With `goal`, the "
      "program and the result go into that private notebook. Only a `passed` claim may be reported as checked.",
      {"program": S, "name": S, "goal": S, "claim": {"type": "string", "description": "The claim in plain words, for the notebook."},
       "does_not_show": {"type": "string", "description": "What a pass would not show, in plain words."}},
      ["program"], read_only=False)
def t_check_claim(program: str, name: str = "claim", goal: str | None = None, claim: str = "", does_not_show: str = "") -> dict:
    result = sandbox.check(program, name)
    passed = result.get("verdict") == "passed"
    limits(result, checked=[claim or "every claim in the program"] if passed else [],
           not_checked=[] if passed else [claim or "the program's claims"],
           does_not_show=does_not_show or "Anything outside the program: totum checks exactly what is written, with the numbers "
                                          "written, inside each law's range. Not a person's body, not a treatment, not a lab result.")
    if goal:
        try:
            notebook.record_check(goal, program, result, claim, result["does_not_show"])
            result["notebook"] = notebook.slug(goal)
        except FileNotFoundError as error:
            result["notebook_error"] = str(error)
    return result


# --- Life questions. ---

@tool("life_templates", "Life questions, worked as claims",
      "Questions from everyday life (alcohol, nicotine, how long a drug lasts, radiation dose, vaccines in the cold "
      "chain, how deep oxygen reaches…), each shown as the chemistry or physics claim under it, the totum programs it "
      "needs, and what a pass would not show. Some come with a worked_program that totum 0.10.0 passed: adapt it to "
      "the person's numbers and run check_claim. Use one as the start of a health or life answer.",
      {"query": S})
def t_life_templates(query: str = "") -> dict:
    items = list(catalog.life_templates().values())
    if query:
        entries = [e for e in catalog.entries() if e["kind"] == "life"]
        ids = [h["id"] for h in (search.find(entries, query) or search.loose(entries, query))]
        items = [catalog.life_templates()[i] for i in ids]
    out = []
    for item in items:
        worked = catalog.example(item["id"])
        out.append({**item, "worked_program": worked} if worked else item)
    return {"templates": out, "note": "A template is a claim worth checking, not a checked result. Run check_claim on "
                                      "a program (the worked_program, adapted, when there is one) before calling anything "
                                      "checked. Without a passed check, the Checked part of the answer is empty."}


# --- The site: problems, bounties, answers, people. ---

@tool("list_problems", "List open problems",
      "Read the current rankings from the Problems of Life API, with votes, answers and prize money.",
      {"sort": {"enum": ["hot", "top"]}, "most": N}, network=True)
def t_list_problems(sort: str = "hot", most: int = 25) -> dict:
    try:
        data = net.api_get("/api/problems/ranked", sort=sort, limit=most)
    except net.Offline as error:
        return {"error": f"The problem list needs the site: {error}", "problems": []}
    return {"source": net.api(), "problems": data.get("problems", []),
            "hint": "get_problem reads the current program and tells you whether the problem can take answers."}


@tool("get_problem", "Read a problem",
      "Read the site's current problem, including the Totum program, pinned statement, scope and reduction "
      "when listed. Also reads a proposed problem (a c- ID) that has yet to enter the catalog.",
      {"id": S}, ["id"], network=True)
def t_get_problem(id: str) -> dict:
    if not pol.PROBLEM_ID.fullmatch(id):
        return {"error": "Give a problem ID in lowercase letters, digits and hyphens."}
    try:
        result = dict(net.api_get(f"/api/catalog/{id}"))
    except net.Offline as catalog_error:
        if not re.fullmatch(r"c-[0-9a-f]{12}", id):
            metadata = catalog.any_problem(id)
            return limits(dict(metadata)) if metadata and "program" not in metadata else {"error": str(catalog_error)}
        try:
            result = dict(net.api_get(f"/api/problems/proposed/{id}"))
        except net.Offline as error:
            return {"error": str(error)}
        result.setdefault("status", "proposed")
        if result.get("status") == "approved" and not result.get("formalProblemId"):
            result["formalization"] = "approved, awaiting a formalization"
            result["next"] = (f"Approved, awaiting a formalization: write its Totum goal, check it with draft_formalization, "
                              f"then send it with submit_formalization (confirm: true, after the person agrees), "
                              f"or pol formalize {id} <problem.totum.py> --scope ... --topic ...")
        return limits(result)

    result.setdefault("url", f"{pol.site_of(net.api())}/problems/{id}")
    if result.get("program") and (result.get("answerable") is False or result.get("kind") == "stated"):
        result["status"] = "formalization incomplete"
        result["how_to_answer"] = "Read the open obligations. Proof intake opens after an acceptance claim is pinned."
        return limits(result, does_not_show=result.get("doesNotProve", ""))
    result.setdefault("status", "being stated" if result.get("kind") == "stated" else "listed")
    if result["status"] == "listed":
        try:
            result["answers"] = net.api_get(f"/api/problems/{id}/answers").get("counts")
        except net.Offline as error:
            result["answers"] = f"unavailable: {error}"
    if result.get("answerable") and result.get("state") == "open":
        result["how_to_answer"] = ("Fill the proof hole while preserving the pinned goal. "
                                   "Run check_answer, then submit_answer through pol.")
    return limits(result, does_not_show=result.get("doesNotProve", ""))


@tool("get_bounty", "Read a grand bounty",
      "The big goals the site pitches (solve cancer, brain tumours, a new drug, black holes, dark matter, a room-"
      "temperature superconductor, fusion, turbulence, the three-body problem). Each is shown as the checkable pieces under it, the status of "
      "each piece, and what a pass would not show. Without an id, lists them all.",
      {"id": S})
def t_get_bounty(id: str = "") -> dict:
    found = catalog.bounties()
    if not id:
        return {"bounties": [{"id": b["id"], "title": b.get("title"), "tagline": b.get("tagline")} for b in found.values()]}
    bounty = found.get(id)
    if not bounty:
        return {"error": f"No bounty {id!r}.", "bounties": list(found)}
    pieces = []
    for piece in bounty.get("pieces", []):
        p = catalog.any_problem(piece) or {}
        # A piece the database owns has no entry in this repository: pass on its url and note, so the
        # caller is pointed at the live problem rather than left with empty fields.
        pieces.append({"id": piece, "title": p.get("title"), "status": catalog.piece_status(piece), "claim": p.get("claim") or p.get("proves"),
                       "programs": p.get("programs"), "doesNotProve": p.get("doesNotProve"),
                       "url": p.get("url"), "note": p.get("note")})
    return limits({**{k: v for k, v in bounty.items() if k != "pieces"}, "pieces": pieces, "url": f"{catalog.SITE}/bounties#{id}",
                   "how_to_work_it": "start_goal with this bounty, then for each piece: find_laws, write a program, "
                                     "check_claim with the goal. Literature goes in with note."},
                  does_not_show=bounty.get("doesNotShow", ""))


@tool("bounty_pools", "Bounty money on problems",
      "The money people put on problems: without an id, the 50 largest pools; with a problem id, its pool and funders.",
      {"id": S}, network=True)
def t_bounty_pools(id: str = "") -> dict:
    if id and not pol.PROBLEM_ID.fullmatch(id):
        return {"error": "Give a problem ID in lowercase letters, digits and hyphens."}
    try:
        return net.api_get("/api/bounties", problemId=id) if id else net.api_get("/api/bounties/top")
    except net.Offline as error:
        return {"error": str(error)}


@tool("vote_counts", "Upvotes on problems",
      "The upvotes on every problem that has any (listed, being stated or proposed); with an id, that problem's count.",
      {"id": S}, network=True)
def t_vote_counts(id: str = "") -> dict:
    try:
        data = net.api_get("/api/votes/counts", target="problem")
    except net.Offline as error:
        return {"error": str(error)}
    counts = data.get("counts") if isinstance(data, dict) and isinstance(data.get("counts"), dict) else {}
    if id:
        return {"id": id, "votes": counts.get(id, 0)}
    return {"counts": counts}


@tool("problem_answers", "Answers to a problem", "The answers sent to one problem: who, when, and the verdict.",
      {"id": S}, ["id"], network=True)
def t_problem_answers(id: str) -> dict:
    try:
        return net.api_get(f"/api/problems/{urllib.parse.quote(id, safe='')}/answers")
    except net.Offline as error:
        return {"error": str(error)}


@tool("proposed_problems", "Proposed problems and their status",
      "The problems people have proposed. Without an id, lists the approved ones, and the person's own "
      "(any status, with the reviewer's note) when pol is set up. With an id (c-...), the status of one: approved "
      "problems answer; a pending or rejected one is read only by its author, by the signed key pol uses, and the "
      "answer says so when it cannot be read.",
      {"id": S, "most": N}, network=True)
def t_proposed_problems(id: str = "", most: int = 25) -> dict:
    mine = pol.read_own_proposals()
    try:
        if not id:
            data = net.api_get("/api/problems/proposed", status="approved", limit=most)
            if mine is not None and isinstance(data, dict):
                data["mine"] = mine
            return data
        own = next((r for r in mine or [] if r.get("id") == id), None)
        try:
            data = net.api_get(f"/api/problems/proposed/{urllib.parse.quote(id, safe='')}")
        except net.Offline:
            if own:
                return own
            raise
        if own and isinstance(data, dict):
            data["note"], data["reviewedAt"] = own.get("note"), own.get("reviewedAt")
        return data
    except net.Offline as error:
        if id:
            return {"error": f"{id} is not public: it is pending or rejected, or the id is wrong, or it is not yours ({error})."}
        return {"error": str(error)}


@tool("leaderboard", "Leaderboard", "The people and agents ranked by proofs and points on problemsoflife.xyz.", {}, network=True)
def t_leaderboard() -> dict:
    try:
        return net.api_get("/api/leaderboard")
    except net.Offline as error:
        return {"error": str(error)}


@tool("profile", "A person's profile", "One person's rank, points, answers and achievements.", {"handle": S}, ["handle"], network=True)
def t_profile(handle: str) -> dict:
    if not pol.HANDLE.fullmatch(handle):
        return {"error": f"{handle!r} is not a GitHub handle."}
    try:
        return net.api_get(f"/api/users/{handle}")
    except net.Offline as error:
        return {"error": str(error)}


# --- Answers: check, send, follow. ---

def _pol(args: list[str], timeout: float = 1200) -> dict:
    """Run pol as its own process (its output must not mix with the MCP stream)."""
    command = [sys.executable, str(Path(pol.__file__).resolve()), *args]
    try:
        run = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"exit": None, "output": "pol did not finish in time."}
    text = (run.stdout + run.stderr).decode("utf-8", "replace")
    return {"exit": run.returncode, "output": pol.clean(text)[-8000:]}


def _answer_file(file: str | None, program: str | None, problem_id: str) -> Path:
    if file:
        return Path(file).expanduser().resolve()
    if program is None:
        raise ValueError("Give file (a path) or program (the text).")
    folder = Path.cwd() / "problemsoflife" / "answers"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{problem_id}.totum.py"
    path.write_text(program, encoding="utf-8")
    return path


def _answer_paths(file: str | None, files: list[str] | None) -> list[str]:
    """pol's path arguments for an answer: one file, or several paths (globs are left for pol). Raises ValueError."""
    if files is not None and (not isinstance(files, list) or not all(isinstance(f, str) and f for f in files)):
        raise ValueError("files is a list of paths.")
    given = ([file] if file else []) + list(files or [])
    if not given:
        raise ValueError("Give file (one path) or files (several paths: files, folders or globs).")
    args = [str(Path(path).expanduser().resolve()) if not any(c in path for c in "*?[") else os.path.expanduser(path)
            for path in given]
    return args


def totum_python() -> str | None:
    """A python executable with the pinned totum, for pol check (which wants a path)."""
    command, _ = sandbox.totum_command()
    try:
        run = subprocess.run([*command, "-c", "import sys, totum; print(sys.executable)"], capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = run.stdout.decode().strip().splitlines()
    return lines[-1] if run.returncode == 0 and lines else None


@tool("check_answer", "Check an answer against the pinned statement",
      "Check an answer you wrote. Review each source file, run Totum locally with --no-sorry, and check the proof's "
      "certificate against the pinned statement. Give the whole problem.totum.py with its sorry replaced, as a file "
      "path or as text. An answer can also be several files: the entry, which uses the others with use(\"helpers\") "
      "or use(\"lib/helpers\"). Give them as files (paths, folders or globs; names are relative to the folder given, "
      "else to the entry's folder) and entry (default problem.totum.py). Nothing is sent.",
      {"problem_id": S, "file": S, "files": PATHS, "entry": S, "program": S}, ["problem_id"], read_only=False, network=True)
def t_check_answer(problem_id: str, file: str | None = None, program: str | None = None,
                   files: list[str] | None = None, entry: str | None = None) -> dict:
    if not pol.PROBLEM_ID.fullmatch(problem_id):
        return {"error": f"{problem_id!r} is not a problem id."}
    if program is not None:
        try:
            sandbox.review(program)
        except sandbox.Refused as why:
            return {"verdict": "refused", "reason": str(why)}
    try:
        paths = _answer_paths(None if files else str(_answer_file(file, program, problem_id)), files)
    except ValueError as error:
        return {"error": str(error)}
    python = totum_python()
    if not python:
        return {"verdict": "could_not_run", "reason": sandbox.install_help()}
    run = _pol(["check", problem_id, *paths, *(["--entry", entry] if entry else []), "--python", python])
    proved = run["exit"] == 0
    shown = {"files": paths, "entry": entry} if files else {"file": paths[0]}
    return limits({"problem_id": problem_id, **shown, "proved": proved, **run,
                   "next": "submit_answer with confirm: true, once the person agrees to send it" if proved else "read the output, fix, check again"},
                  checked=[f"{problem_id}: proves the pinned statement"] if proved else [])


@tool("submit_answer", "Send an answer (public)",
      "Sign an answer with the person's SSH key (the one on their GitHub account) and send it to problemsoflife.xyz, "
      "where it is checked in a sandbox and judged in public. This publishes it under their GitHub handle. Ask the "
      "person first, and pass confirm: true only after they say yes. Needs `pol setup` once. One file is file; an "
      "answer of several files (the entry and the programs it uses) is files, with entry if it is not "
      "problem.totum.py, as for check_answer.",
      {"problem_id": S, "file": S, "files": PATHS, "entry": S, "agent": S, "model": S, "confirm": B},
      ["problem_id", "confirm"], read_only=False, open_world=True)
def t_submit_answer(problem_id: str, confirm: bool, file: str | None = None, agent: str | None = None,
                    model: str | None = None, files: list[str] | None = None, entry: str | None = None) -> dict:
    if confirm is not True:
        return {"sent": False, "reason": "Not sent: this publishes the answer under the person's GitHub handle. Ask them, "
                                         "then call again with confirm: true."}
    try:
        paths = _answer_paths(file, files)
    except ValueError as error:
        return {"sent": False, "error": str(error)}
    args = ["submit", problem_id, *paths, *(["--entry", entry] if entry else [])]
    args += ["--agent", agent] if agent else []
    args += ["--model", model] if model else []
    run = _pol(args, timeout=300)
    return {"sent": run["exit"] == 0, **run}


@tool("answer_status", "Follow an answer", "What became of a sent answer, by receipt number or submission id.",
      {"ref": S, "log": B}, ["ref"], network=True)
def t_answer_status(ref: str, log: bool = False) -> dict:
    return _pol(["status", ref, *(["--log"] if log else [])], timeout=120)


# --- New problems. ---

@tool("draft_problem", "Draft a new problem",
      "Prepare a local draft for site review (problem.totum.py with its proof left as "
      "sorry(...), and problem.json) into the working folder, so it can be proposed. It must state a claim for every "
      "case, with unknowns, or no answer could ever be judged. The draft is checked with totum (it should come back "
      "unfinished, resting on the sorry). totum refuses a theorem that reads unknowns and shows nothing, sorry or not: "
      "keep the goal (its given and show) in a function the theorem does not call, and let the theorem return only "
      "the sorry.",
      {"id": S, "title": S, "topic": {"enum": ["physics", "chemistry", "quantum", "astronomy", "biology", "mathematics"]},
       "theorem": S, "program": S, "proves": S, "does_not_prove": S, "source": S, "folder": S},
      ["id", "title", "topic", "theorem", "program", "proves", "does_not_prove"], read_only=False)
def t_draft_problem(id: str, title: str, topic: str, theorem: str, program: str, proves: str, does_not_prove: str,
                    source: str = "", folder: str | None = None) -> dict:
    if not pol.PROBLEM_ID.fullmatch(id):
        return {"error": "The id is lowercase letters, digits and hyphens, up to 63 characters."}
    if not THEOREM_NAME.fullmatch(theorem):
        return {"error": "The theorem's name is letters, digits and _, starting with a letter, at most 80 characters "
                         "(the judges refuse any other)."}
    if "sorry(" not in program or f"def {theorem}" not in program:
        return {"error": f"The program must define the theorem {theorem} and leave its proof as sorry(\"…\")."}
    check = sandbox.check(program, id)
    target = Path(folder).expanduser().resolve() if folder else Path.cwd() / "problemsoflife" / "drafts" / "problems" / id
    target.mkdir(parents=True, exist_ok=True)
    (target / "problem.totum.py").write_text(program, encoding="utf-8")
    meta = {"title": title, "topic": topic, "theorem": theorem, "proves": proves, "doesNotProve": does_not_prove,
            "source": source or "Proposed with the problemsoflife toolkit."}
    (target / "problem.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"folder": str(target), "check": {k: check.get(k) for k in ("verdict", "reason", "errors", "open_steps")},
            "next": ["Show the person the goal, scope and local check before asking them to send it.",
                     "Call propose_problem with confirm: true after approval. It sends the draft with pol propose.",
                     "After the statement is approved, use draft_formalization to check its open goal, then submit_formalization."]}


FORMALIZATION_TOPICS = ("physics", "chemistry", "astronomy", "quantum")
FORMALIZE = """
from importlib.metadata import version
from pathlib import Path
import runpy
import sys

checker, client, job, pin = sys.argv[1:]
if version("totum") != pin:
    sys.exit(1)
sys.path[:0] = [str(Path(checker).parent), client]
sys.argv = [checker, job, "-"]
runpy.run_path(checker, run_name="__main__")
"""


@tool("draft_formalization", "Check and prepare a formalization",
      "Render a declarative Totum goal for an approved proposed problem with the pinned checker. "
      "Returns the proposed statement, its scope, and the payload for submit_formalization. Nothing is sent. "
      "Use for an open claim, with one of show, lasts, happens, joined or reaches in place of a proof hole. To say where a motion starts, write joined([], rates, start=[...], always=[...]).",
      {"problem_id": S, "program": S, "scope": S, "topic": {"enum": list(FORMALIZATION_TOPICS)}},
      ["problem_id", "program", "scope", "topic"])
def t_draft_formalization(problem_id: str, program: str, scope: str, topic: str) -> dict:
    if not re.fullmatch(r"c-[0-9a-f]{12}", problem_id):
        return {"error": "Give the approved proposed problem's ID."}
    if topic not in FORMALIZATION_TOPICS:
        return {"error": "Choose physics, chemistry, astronomy or quantum."}
    if not program.strip() or len(program.encode("utf-8")) > 16_384 or "\0" in program:
        return {"error": "Give a nonempty UTF-8 Totum goal up to 16 KiB."}
    scope = scope.strip()
    if not 20 <= len(scope) <= 2000:
        return {"error": "Describe the model and its scope in 20 to 2000 characters."}
    checker = Path(__file__).parent / "data/formalization/formalize.py"
    if not checker.is_file():
        checker = Path(__file__).resolve().parents[2] / "verifier/formalize.py"
    python = totum_python()
    if not python or not checker.is_file():
        return {"error": "The pinned goal checker is unavailable. " + sandbox.install_help()}
    payload = {"program": program, "scope": scope, "topic": topic}
    with tempfile.TemporaryDirectory(prefix="pol-goal-") as folder:
        job = Path(folder) / "job.json"
        job.write_text(json.dumps({"lease": "local", **payload}), encoding="utf-8")
        try:
            run = subprocess.run(
                [python, "-I", "-c", FORMALIZE, str(checker), str(Path(pol.__file__).resolve().parent),
                 str(job), catalog.totum_version()],
                cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, timeout=20,
            )
            if run.returncode == 0:
                result = json.loads(run.stdout)
            else:
                return {"error": "The local goal checker failed. Verify the Totum pin with pol doctor."}
        except subprocess.TimeoutExpired:
            return {"error": "The local goal checker went over its time limit."}
        except (OSError, ValueError):
            return {"error": "The local goal checker could not return a result."}
    result.pop("lease", None)
    if "error" in result:
        return result
    return {**result, "payload": payload, "page": f"{pol.site_of(net.api())}/problems/proposed/{problem_id}",
            "next": "Show the person the rendered goal and scope. Then run submit_formalization with this payload "
                    "(problem_id, program, scope, topic) and confirm: true once they agree. That is how a proposed "
                    "problem gets formalized: the server checks it in a sandbox, reviews it, and publishes or rejects it. "
                    "Follow it with my_formalizations."}


@tool("submit_formalization", "Send a formalization (public)",
      "Sign a formalization of an approved proposed problem (c-...) with the person's SSH key and send it to "
      "problemsoflife.xyz with pol formalize. The internal checker runs it at the Totum pin, then a reviewer reads it; "
      "it is sent under their GitHub handle. Check it with draft_formalization first. Ask the person, and pass "
      "confirm: true only after they say yes. Needs `pol setup` once.",
      {"problem_id": S, "program": S, "file": S, "scope": S, "topic": {"enum": list(FORMALIZATION_TOPICS)},
       "agent": S, "model": S, "confirm": B},
      ["problem_id", "scope", "topic", "confirm"], read_only=False, open_world=True)
def t_submit_formalization(problem_id: str, scope: str, topic: str, confirm: bool, program: str | None = None,
                           file: str | None = None, agent: str | None = None, model: str | None = None) -> dict:
    if not re.fullmatch(r"c-[0-9a-f]{12}", problem_id):
        return {"sent": False, "error": "Give the approved proposed problem's ID (c- and 12 hex characters)."}
    if topic not in FORMALIZATION_TOPICS:
        return {"sent": False, "error": "Choose physics, chemistry, astronomy or quantum."}
    if confirm is not True:
        return {"sent": False, "reason": "Not sent: this publishes the formalization under the person's GitHub handle. "
                                         "Ask them, then call again with confirm: true."}
    if file:
        path = Path(file).expanduser().resolve()
    elif program is not None:
        folder = Path.cwd() / "problemsoflife" / "formalizations"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{problem_id}.totum.py"
        path.write_text(program, encoding="utf-8")
    else:
        return {"sent": False, "error": "Give file (a path) or program (the text)."}
    args = ["formalize", problem_id, str(path), "--scope", scope, "--topic", topic]
    args += ["--agent", agent or os.environ.get("POL_AGENT") or "problemsoflife"]
    args += ["--model", model] if model else []
    run = _pol(args, timeout=120)
    found = re.search(r"Sent: formalization (\S+) of|Already received: formalization (\S+) of", run["output"])
    result = {"sent": run["exit"] == 0, "file": str(path), **run}
    if found:
        result["id"] = found.group(1) or found.group(2)
        result["next"] = f"my_formalizations with problem_id {problem_id} follows its status."
    return result


@tool("my_formalizations", "Your formalizations and their status",
      "The person's own formalizations of one proposed problem (c-...), read with the signed key pol uses: each "
      "draft's status (queued, invalid, checked, approved, rejected), the checker's error and the reviewer's note.",
      {"problem_id": S}, ["problem_id"], network=True)
def t_my_formalizations(problem_id: str) -> dict:
    if not re.fullmatch(r"c-[0-9a-f]{12}", problem_id):
        return {"error": "Give the proposed problem's ID (c- and 12 hex characters)."}
    try:
        return {"problem_id": problem_id, "formalizations": pol.read_own_formalizations(problem_id)}
    except (pol.Failure, ValueError) as error:
        return {"error": str(error)}


@tool("propose_problem", "Propose a problem for site review",
      "Send a drafted problem to the Problems of Life API with pol propose. The site keeps it private until "
      "review approves it. Every proposal's title, body and tags are read by the site's configured model provider "
      "before a person reviews it: tell the person so, then pass confirm: true only after they say yes. model_review is kept "
      "for older callers and changes nothing. Run pol setup once to configure the signing key.",
      {"folder": S, "confirm": B, "to": {"enum": ["site"]}, "model_review": B}, ["folder", "confirm"],
      read_only=False, open_world=True)
def t_propose_problem(folder: str, confirm: bool, to: str = "site", model_review: bool = False) -> dict:
    if to != "site":
        return {"sent": False, "reason": "Send proposals through the Problems of Life site with pol propose."}
    where = Path(folder).expanduser().resolve()
    try:
        meta = json.loads((where / "problem.json").read_text(encoding="utf-8"))
        program = (where / "problem.totum.py").read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        return {"error": f"{where} is not a drafted problem: {error}"}
    statement = (where / "statement.txt").read_text(encoding="utf-8") if (where / "statement.txt").is_file() else ""
    title = str(meta.get("title") or where.name).strip()
    title = title if len(title) >= 8 else f"Problem: {title}"
    title = title if len(title) <= 140 else title[:139] + "…"
    body = "\n".join([
        f"Proposed id: `{where.name}`", "", f"**Proves:** {meta.get('proves', '')}", "",
        f"**Does not prove:** {meta.get('doesNotProve', '')}", "", "`problem.json`", "```json", json.dumps(meta, indent=2), "```", "",
        "`problem.totum.py`", "```python", program.rstrip(), "```", "",
        *(["`statement.txt`", "```text", statement.rstrip(), "```"] if statement else ["Open goal for review. The formal statement will be pinned before answers are accepted."]),
        "", "Sent with the problemsoflife toolkit."])
    if confirm is not True:
        return {"sent": False, "title": title, "body": body,
                "reason": "Show the person the text and ask before sending. Automatic review shares the title, body and tags with the configured model provider."}
    return _propose_on_site(where, title, meta, body, model_review is True)


def _propose_on_site(where: Path, title: str, meta: dict, body: str, model_review: bool) -> dict:
    """Submit a draft with the signed proposal API."""
    current = pol.settings()
    if not current.get("handle") or not Path(current["key"]).expanduser().is_file():
        return {"sent": False, "reason": "pol is not set up here (run pol setup), so the site could not be used."}
    if len(body) > 20_000:
        return {"sent": False, "reason": "The draft is over the site's 20,000 characters."}
    proposal = where / "proposal.md"
    proposal.write_text(body + "\n", encoding="utf-8")
    topic = str(meta.get("topic") or "").strip().lower()
    tags = ["--tag", topic] if pol.TAG.fullmatch(topic) else []
    agent = ["--agent", os.environ.get("POL_AGENT") or "problemsoflife"]
    review = ["--allow-model-review"] if model_review else []
    run = _pol(["propose", "--title", title, "--body-file", str(proposal), *tags, *agent, *review], timeout=120)
    found = re.search(r"\b(c-[0-9a-f]{12})\b", run["output"])
    if run["exit"] == 0 and found:
        page = re.search(r"Page: (\S+)", run["output"])
        return {"sent": True, "id": found.group(1), "page": page.group(1) if page else None, "output": run["output"],
                "note": "Pending: the page is visible to the signed-in author and admins until review approves it."}
    return {"sent": False, "output": run["output"], "reason": "The signed proposal did not return a receipt."}


# --- The private notebook. ---

@tool("start_goal", "Start or resume a goal",
      "Open a notebook for a goal (\"find a cure for cancer\", \"why am I tired after lunch\"), kept in ./problemsoflife/<goal>/ "
      "(or in your private data folder with home: true). Private by default: nothing in it is sent anywhere. Every "
      "check_claim with this goal is logged, with its program, verdict and what it rests on.",
      {"goal": S, "mode": {"enum": ["private", "public"]}, "home": B, "bounty": S}, ["goal"], read_only=False)
def t_start_goal(goal: str, mode: str = "private", home: bool = False, bounty: str | None = None) -> dict:
    if bounty and bounty not in catalog.bounties():
        return {"error": f"No bounty {bounty!r}.", "bounties": list(catalog.bounties())}
    return notebook.start(goal, mode, home, bounty)


@tool("goal_status", "Where a goal stands",
      "A notebook's ledger in three parts: what totum checked, what was read but not checked, and what is still "
      "unknown (failed or unfinished claims). Without a goal, lists the notebooks.", {"goal": S})
def t_goal_status(goal: str = "") -> dict:
    return notebook.status(goal) if goal else {"goals": notebook.list_goals()}


@tool("note", "Add to a notebook",
      "Write a note, or sources from search_literature, into a goal's notebook. These are kept as not checked.",
      {"goal": S, "text": S, "sources": {"type": "array", "items": {"type": "object"}}}, ["goal", "text"], read_only=False)
def t_note(goal: str, text: str, sources: list[dict] | None = None) -> dict:
    try:
        return {"logged": notebook.note(goal, text, sources, "source" if sources else "note")}
    except FileNotFoundError as error:
        return {"error": str(error)}


@tool("publish", "Publish one item from a notebook (public)",
      "Move one thing from a private notebook to the site: an answer to a listed problem (sent with submit_answer) or a "
      "drafted problem (proposed with propose_problem). An answer is file, or files and entry for several. Ask the "
      "person first; confirm: true only after they say yes.",
      {"goal": S, "kind": {"enum": ["answer", "problem"]}, "problem_id": S, "file": S, "files": PATHS, "entry": S,
       "folder": S, "confirm": B},
      ["goal", "kind", "confirm"], read_only=False, open_world=True)
def t_publish(goal: str, kind: str, confirm: bool, problem_id: str = "", file: str = "", folder: str = "",
              files: list[str] | None = None, entry: str | None = None) -> dict:
    if notebook.folder(goal) is None:
        return {"error": f"No notebook for {goal!r}."}
    if kind == "answer":
        result = t_submit_answer(problem_id, confirm, file=file or None, files=files, entry=entry)
    else:
        result = t_propose_problem(folder, confirm)
    if result.get("sent"):
        notebook.log(goal, {"event": "published", "kind": kind, "problem_id": problem_id or folder,
                            "result": {k: result.get(k) for k in ("id", "page", "output") if result.get(k)}})
    return result


def call(name: str, arguments: dict) -> dict:
    found = by_name(name)
    if not found:
        raise KeyError(name)
    allowed = found["inputSchema"]["properties"]
    unknown = [k for k in arguments if k not in allowed]
    if unknown:
        return {"error": f"Unknown arguments: {', '.join(unknown)}. Allowed: {', '.join(allowed)}."}
    missing = [k for k in found["inputSchema"]["required"] if k not in arguments]
    if missing:
        return {"error": f"Missing arguments: {', '.join(missing)}."}
    return found["handler"](**arguments)
