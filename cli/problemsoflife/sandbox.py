"""Run a totum program an agent wrote, with care, and say what it showed.

This is a guard, not a jail. Checking a totum program runs it as Python on this computer. Before it
runs, the program is read (never run) and refused if it imports anything but a few harmless modules,
touches a dunder name, or calls open, exec, eval and the like. Then it runs in a fresh folder, as
`python -I`, with limits on time, CPU and memory. The agent that asked already has a shell; this keeps
a program from doing by accident what the person did not ask for.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import catalog
from ._pol import pol
from .paths import cache_dir

WALL_SECONDS = 120
CPU_SECONDS = 90
MEMORY_MB = 2048
VERSION_ERROR = 78
VERSION_GATE = "version-gate.txt"

# Runs totum as the `totum` command does, after capping this process's CPU time and memory.
RUN = """
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
try:
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, ({cpu}, {cpu}))
    resource.setrlimit(resource.RLIMIT_AS, ({mem}, {mem}))
except Exception:
    pass
try:
    installed = version("totum")
except PackageNotFoundError:
    installed = None
if installed != {wanted!r}:
    Path({version_gate!r}).write_text(installed or "", encoding="utf-8")
    if installed is not None:
        print("Installed totum version: " + installed)
    sys.exit({version_error})
from totum.cli import main
sys.argv[0] = "totum"
sys.exit(main())
"""


Refused = pol.ProgramRefused
review = pol.review_program


def totum_command() -> tuple[list[str], str]:
    """The Python that runs totum, as a command, and where it came from.

    POL_TOTUM_PYTHON first (a Python with totum installed); else uvx with the release the judges
    pin; else this Python, if it has totum.
    """
    version = catalog.totum_version()
    given = os.environ.get("POL_TOTUM_PYTHON", "").strip()
    if given:
        return [os.path.abspath(os.path.expanduser(given))], "POL_TOTUM_PYTHON"
    uvx = shutil.which("uvx")
    if uvx:
        return [uvx, "--quiet", "--python", "3.14", "--from", f"totum=={version}", "python"], f"uvx totum=={version}"
    return [sys.executable], "this Python"


def probe() -> dict:
    """Whether totum can be imported by the chosen Python, and its version."""
    command, origin = totum_command()
    try:
        run = subprocess.run([*command, "-c", pol.PROBE], stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"ok": False, "error": str(error), "origin": origin}
    lines = run.stdout.decode("utf-8", "replace").strip().splitlines()
    try:
        found = json.loads(lines[-1])
    except (IndexError, ValueError):
        found = {"ok": False, "error": pol.clean(run.stderr.decode("utf-8", "replace"))[-500:]}
    return {**found, "origin": origin, "wanted": catalog.totum_version()}


def install_help() -> str:
    version = catalog.totum_version()
    return (f"totum {version} is not available. Install uv (https://docs.astral.sh/uv/) so the toolkit can run "
            f"`uvx totum=={version}`, or make a Python 3.14 environment with `pip install totum=={version}` and set "
            "POL_TOTUM_PYTHON to its python.")


ERROR = re.compile(r"(?P<file>[^\s:]+\.totum\.py):(?P<line>\d+): error: (?P<message>.*)")
SUMMARY = re.compile(r"(?P<file>[^\s:]+\.totum\.py): (?P<state>[a-z ]+) \((?P<detail>.*)\)")
RESTS = re.compile(r"  (?P<claim>.+?): rests on (?P<basis>.+)")
SORRY = re.compile(r"  (?P<file>[^\s:]+\.totum\.py):(?P<line>\d+): theorem '(?P<name>[^']+)'")


def parse(output: str) -> dict:
    """totum's output, in parts: errors with their lines, what each claim rests on, open steps, and
    anything the program printed."""
    errors, rests, sorries, printed, summary = [], [], [], [], None
    for raw in output.splitlines():
        if m := ERROR.fullmatch(raw):
            errors.append({"line": int(m["line"]), "message": m["message"], "detail": []})
        elif raw.startswith("  ") and errors and not RESTS.fullmatch(raw) and not SORRY.fullmatch(raw) and summary is None:
            errors[-1]["detail"].append(raw.strip())
        elif m := SUMMARY.fullmatch(raw):
            summary = {"state": m["state"], "detail": m["detail"]}
        elif m := RESTS.fullmatch(raw):
            rests.append({"claim": m["claim"], "rests_on": m["basis"]})
        elif m := SORRY.fullmatch(raw):
            sorries.append({"line": int(m["line"]), "theorem": m["name"], "to_show": ""})
        elif raw.strip().startswith("to show:") and sorries:
            sorries[-1]["to_show"] = raw.strip()[len("to show:"):].strip()
        elif summary is None and not raw.startswith("  "):
            printed.append(raw)
    return {"summary": summary, "errors": errors, "rests_on": rests, "open_steps": sorries, "printed": printed}


def check(program: str, name: str = "claim") -> dict:
    """Review, then run, a totum program. Returns the verdict and the evidence behind it."""
    digest = hashlib.sha256(program.encode("utf-8")).hexdigest()
    base = {"sha256": digest, "totum": catalog.totum_version()}
    try:
        review(program)
    except Refused as why:
        return {**base, "verdict": "refused", "reason": str(why), "ran": False}
    command, origin = totum_command()
    stem = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-") or "claim"
    folder = cache_dir() / "runs" / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    folder.mkdir(parents=True, exist_ok=True)
    source, proofs, log = folder / f"{stem}.totum.py", folder / "proofs.json", folder / "totum.log"
    source.write_text(program, encoding="utf-8")
    runner = RUN.format(cpu=CPU_SECONDS, mem=MEMORY_MB * 1024 * 1024,
                        wanted=base["totum"], version_error=VERSION_ERROR, version_gate=VERSION_GATE)
    started = time.monotonic()
    try:
        code, cpu, _ = pol.run_limited([*command, "-I", "-c", runner, "--evidence", "--sorries", "--proofs", proofs.name, source.name],
                                       cwd=folder, output=log, wall_seconds=WALL_SECONDS)
    except OSError as error:
        return {**base, "verdict": "could_not_run", "reason": f"{error}. {install_help()}", "ran": False}
    seconds = round(time.monotonic() - started, 1)
    output = pol.clean(log.read_text(encoding="utf-8", errors="replace"))
    version_gate = folder / VERSION_GATE
    if code == VERSION_ERROR and version_gate.is_file():
        installed = pol.clean(version_gate.read_text(encoding="utf-8"))
        reason = f"Installed totum version: {installed}. {install_help()}" if installed else install_help()
        return {**base, "ran": False, "runner": origin, "verdict": "could_not_run", "reason": reason}
    found = parse(output)
    result = {**base, "ran": True, "runner": origin, "seconds": seconds, "folder": str(folder), **found}
    if code is None:
        result.update(verdict="timeout", reason=f"totum ran for more than {WALL_SECONDS} s.")
    elif found["summary"] is None and not found["errors"]:
        tail = output.strip().splitlines()[-12:]
        missing = "No module named 'totum'" in output or "No interpreter found" in output or "No solution found" in output
        result.update(verdict="could_not_run", reason=install_help() if missing else "totum did not finish: " + " | ".join(tail))
    elif code != 0 or found["errors"]:
        result.update(verdict="failed", reason="totum named the claims that are false or malformed.")
    elif found["open_steps"]:
        result.update(verdict="unfinished", reason="Every finished claim holds, but some steps rest on sorry.")
    else:
        result.update(verdict="passed", reason="totum checked every claim in the program.")
    if proofs.is_file():
        result["proofs_file"] = str(proofs)
    result["output"] = output[-6000:]
    return result
