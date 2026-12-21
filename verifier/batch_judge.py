"""Judge a batch of answers. Runs in the trusted job `judge`: it never runs an answer's code.

The untrusted job ran each answer in its own sandbox and left three files in storage: meta.json
(written by the runner), run.log and proofs.json. This downloads them and reads them as plain data.
It checks each proofs.json with totum's standalone certificate checker in a child process with hard
limits, so one answer cannot stall or crash the judging of the others. An answer can write any
proofs.json it likes, so before the child hands back a theorem's text it makes sure that the text
can be trusted (see distrust()). Then this writes one verdict per answer.
docs/answer-protocol.md, sections 4.3 to 5.2, says what goes in and what comes out.

Usage:
  python verifier/batch_judge.py --inputs inputs.json --out verdicts.json

Exit code 0 once verdicts.json is written, whatever the verdicts are. 2 when the inputs cannot be
read or the certificate checker does not run at all. 3 when the totum installed here is not the one
the answers ran with (the inputs name it): a newer or older checker could refuse a good proof. On 2
and 3 nothing is judged and no verdicts file is written. 3 also when the installed totum is older
than the rename of its package (3ae335d, 2026-12-14): its package is `chemlean`, which this does not
read. It prints counts and one short line per answer, never a URL, a log or a proof: Actions logs are
public. Needs only the standard library and `totum.certificates` from a totum installed from git.
"""

import argparse
import hashlib
import http.client
import importlib.metadata
import json
import os
import re
import resource
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    from totum import certificates
except ModuleNotFoundError as missing:
    if missing.name != "totum":
        raise
    # judge.yml installs the totum a batch was claimed with. Before 3ae335d its package was `chemlean`,
    # with another certificate format and checks: this judge does not read it, so it judges nothing.
    print("The totum installed here has no package `totum`: it is not installed, or it is older than "
          "3ae335d (2026-12-14), when the package was `chemlean`. This judge reads only `totum`. "
          "Nothing was judged.", file=sys.stderr)
    sys.exit(3)
from goal_statement import GOAL_MARKER, render_goal
from judge import MAX_LOG_CHARS, MAX_PROOFS_BYTES, different_statement, normal, render

META_BYTES = 65_536
LOG_BYTES = 1_000_000
FETCH_TRIES = 4  # the first try, then up to 3 more after a network error or a 5xx
FETCH_TIMEOUT_SECONDS = 30
RETRY_SECONDS = 1.0  # doubles after each retry
CHECK_CPU_SECONDS = 20
CHECK_MEMORY_BYTES = 2 << 30
CHECK_WALL_SECONDS = 60
# What the API takes (its batch routes), counted as JavaScript does: in UTF-16
# code units. One verdict over a limit would make it refuse the whole batch.
MAX_REASON = 2_000
MAX_PROVED_INSTEAD = 20_000
MAX_WALL_MS = 86_400_000
# What a child reports back, so that its answer stays small.
MAX_PROBLEMS = 5
MAX_PROBLEM_CHARS = 300
MAX_FOUND = 10
MAX_TEXT_CHARS = 50_000
# A name that certificates.py prints as it is must be plain, so that it cannot pass for statement text.
PLAIN_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?: [A-Za-z0-9_]+)*")
MAX_NAME_CHARS = 40
MAX_THEOREM_NAME_CHARS = 80  # a theorem name may be longer than an unknown's (#88)
# The steps that name another statement by its number, and how long each is: ["use", statement,
# which, into, given, bounds] and ["kept", statement, which, at, names, given, each]. A link of
# `joined`, {"statement": statement, ...}, names one too.
NAMING_STEPS = {"use": 6, "kept": 7}
# Every step of the totum versions this file was checked against (e39362c, 50ac9f0, 3ae335d, f9e66d0 and f680444).
# 3ae335d added `window`, which compares two integrals (atoms) and names no statement. f9e66d0 (0.10.0) added
# below, between_bound, box_bound, box_equation, complex_gamma_equation, complex_gamma_value, exp_midpoint,
# exp_quadratic, exp_strict, gamma_positive, gamma_prime_sign, log_enclosure and pi_positive. Each takes atom
# numbers, coordinates, sides or the number of a fact in its own proof (`why`, `reasons`), and none a statement
# (certificates.py: only _use and _keep read self.statements). f680444 (0.11.0) added no step.
# test_batch_judge.py fails if the installed totum has another: it might name a statement.
KNOWN_STEPS = {
    "above", "absurd", "equal", "exists", "exp", "exp_add", "exp_bound", "exp_log", "exp_mono",
    "exp_zero", "factors", "floor", "given", "import", "increases", "integral", "kept", "least",
    "log_bound", "log_exp", "log_mono", "lower", "moving", "multiple", "nonzero", "square", "sum",
    "use", "whole", "window",
    "below", "between_bound", "box_bound", "box_equation", "complex_gamma_equation", "complex_gamma_value",
    "exp_midpoint", "exp_quadratic", "exp_strict", "gamma_positive", "gamma_prime_sign", "log_enclosure",
    "pi_positive",
}

RESULTS = ("proved", "not_proved", "infra_error")
NOT_THEIR_FAULT = "This is not the answer's fault."
BAD_META = f"The runner's meta.json is not as docs/answer-protocol.md 4.2 says. {NOT_THEIR_FAULT}"
# The totum the runner installed, as the claim gave it and the judge inputs repeat it (protocol 4.1, 4.3).
TOTUM_SPEC = re.compile(r"git\+https://github\.com/tinyhumansai/totum@([0-9a-f]{40})")


class DownloadFailed(Exception):
    """An output could not be downloaded, even after retries. Never the answer's fault."""


# --- Reading the inputs and the outputs. ---


def read_inputs(path: Path) -> tuple[list[dict], object]:
    """The answers of protocol 4.3, with the fields this uses, and the totum spec as the inputs give it
    in `totum` (checked by wrong_totum()). A ValueError says what is wrong."""
    inputs = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(inputs, dict) or not isinstance(inputs.get("answers"), list):
        raise ValueError("there is no list of answers")
    answers = []
    for number, one in enumerate(inputs["answers"]):
        where = f"answer {number}"
        if not isinstance(one, dict):
            raise ValueError(f"{where} is not an object")
        # An id goes back as it came, in a UTF-8 file: a lone surrogate could not be written.
        if not isinstance(one.get("id"), str) or not one["id"] or clean(one["id"]) != one["id"]:
            raise ValueError(f"{where} has no id")
        if type(one.get("attempt")) is not int or one["attempt"] < 1:
            raise ValueError(f"{where} has no attempt number")
        if not isinstance(one.get("theorem"), str) or not one["theorem"]:
            raise ValueError(f"{where} has no theorem name")
        if not isinstance(one.get("statement"), str) or not normal(one["statement"]):
            raise ValueError(f"{where} has no pinned statement")
        outputs = one.get("outputs")
        if not isinstance(outputs, dict):
            raise ValueError(f"{where} has no outputs")
        links = {name: outputs.get(name) for name in ("meta", "log", "proofs")}
        for name, url in links.items():
            if url is not None and (
                not isinstance(url, str) or urllib.parse.urlsplit(url).scheme not in ("http", "https")
            ):
                raise ValueError(f"{where} has a {name} link that is not http or https")
        answers.append(
            {
                "id": one["id"],
                "attempt": one["attempt"],
                "theorem": one["theorem"],
                "pinned": normal(one["statement"]),
                "outputs": links,
            }
        )
    return answers, inputs.get("totum")


def installed_totum() -> str | None:
    """The totum commit installed here, as pip recorded it when it installed from git. None if it did not."""
    try:
        record = json.loads(importlib.metadata.distribution("totum").read_text("direct_url.json") or "{}")
        commit = record.get("vcs_info", {}).get("commit_id")
    except (importlib.metadata.PackageNotFoundError, ValueError, AttributeError):
        return None
    return commit if isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit) else None


def wrong_totum(spec: object, installed: str | None) -> str | None:
    """Why this totum must not judge answers that ran with `spec`, in one line. None if it may."""
    match = TOTUM_SPEC.fullmatch(spec) if isinstance(spec, str) else None
    if match is None:
        return ("The judge inputs do not name the totum commit the answers ran with "
                "(docs/answer-protocol.md 4.3). Nothing was judged.")
    if installed is None:
        return ("pip recorded no commit for the totum installed here, so it may not be the one the answers "
                f"ran with ({match[1]}). Install that spec from git. Nothing was judged.")
    if installed != match[1]:
        return f"The answers ran with totum {match[1]}, but {installed} is installed here. Nothing was judged."
    return None


def fetch(url: str | None, most: int) -> bytes | None:
    """GET a presigned URL and read at most `most` bytes. None when the file is missing: no URL, or 404.

    Network errors, 408, 429 and 5xx are tried again. Any other status raises DownloadFailed.
    """
    if url is None:
        return None
    for attempt in range(FETCH_TRIES):
        if attempt:
            time.sleep(RETRY_SECONDS * 2 ** (attempt - 1))
        try:
            with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT_SECONDS) as response:
                body = response.read(most)
                size = response.headers.get("Content-Length", "")
            if re.fullmatch(r"[0-9]+", size) and len(body) < min(int(size), most):
                continue  # cut short on the way: try again
            return body
        except urllib.error.HTTPError as error:
            error.close()
            if error.code == 404:
                return None
            if error.code < 500 and error.code not in (408, 429):
                raise DownloadFailed(error.code) from None
        except (OSError, http.client.HTTPException):
            pass  # a network error: try again
    raise DownloadFailed("out of tries")


def clean(text: str) -> str:
    """Text that can be written as UTF-8: a lone surrogate, which JSON may carry, becomes "?"."""
    return text.encode("utf-8", "replace").decode("utf-8")


def shorten(text: str, most: int) -> str:
    """At most `most` UTF-16 code units, as JavaScript counts length, with … where it was cut."""
    text = clean(text)
    data = text.encode("utf-16-le")
    return text if len(data) <= 2 * most else data[: 2 * (most - 1)].decode("utf-16-le", "ignore") + "…"


def log_tail(body: bytes | None) -> str:
    """The last 3000 characters of run.log, counted in UTF-16 code units as the API counts them."""
    if not body:
        return ""
    data = body.decode("utf-8", errors="replace").encode("utf-16-le")
    return data[-2 * MAX_LOG_CHARS :].decode("utf-16-le", "ignore")


# --- Deciding. ---


def verdict(answer: dict, result: str, reason: str, tail: str = "", fingerprint: str | None = None,
            instead: str | None = None, wall_ms: int | None = None, ran: bool = True) -> dict:
    """One verdict: the fields of protocol 4.4 and `wallMs`, cut to what the API takes.

    `"ran": false` is there only when the answer's own code never started, so the try is not its own.
    """
    one = {
        "id": answer["id"],
        "attempt": answer["attempt"],
        "result": result,
        "reason": shorten(reason, MAX_REASON),
        "certFingerprint": fingerprint,
        "provedInstead": None if instead is None else shorten(instead, MAX_PROVED_INSTEAD),
        "logTail": tail,
        "wallMs": wall_ms,
    }
    if not ran:
        one["ran"] = False
    return one


def judge(answer: dict, folder: Path) -> dict:
    """Decide one answer, as protocol 4.4 says. Raises DownloadFailed when storage does not answer."""
    outputs = answer["outputs"]
    tail = log_tail(fetch(outputs["log"], LOG_BYTES))
    wall_ms = None  # The run's time from meta.json, which the API uses to give back unused CPU time.

    def done(result: str, reason: str, **more) -> dict:
        return verdict(answer, result, reason, tail, wall_ms=wall_ms, **more)

    body = fetch(outputs["meta"], META_BYTES + 1)
    if body is None:
        return done("infra_error", f"The runner left no meta.json, so the check did not finish. {NOT_THEIR_FAULT}")
    meta = read_meta(body, answer)
    if meta is None:
        return done("infra_error", BAD_META)
    wall_ms = wall_ms_of(meta)
    if meta.get("infra") is not None:
        infra = meta["infra"]
        code = infra if isinstance(infra, str) and re.fullmatch(r"[a-z0-9_]{1,40}", infra) else "infra"
        return done("infra_error", f"The check could not run ({code}). {NOT_THEIR_FAULT}", ran=not never_ran(meta))
    timed_out, out_of_memory, code = meta.get("timedOut", False), meta.get("oomKilled", False), meta.get("exitCode")
    if type(timed_out) is not bool or type(out_of_memory) is not bool:
        return done("infra_error", BAD_META)
    if timed_out:
        return done("not_proved", "It ran out of time.")
    if out_of_memory:
        return done("not_proved", "It ran out of memory.")
    if type(code) is not int:
        return done("infra_error", BAD_META)
    if code != 0:
        if code == 1 and meta.get("started") is False:
            return done("not_proved", "The source review refused the answer. The log says why.")
        return done("not_proved", f"totum did not accept the answer (exit code {code}). The log says why.")

    proofs = fetch(outputs["proofs"], MAX_PROOFS_BYTES + 1)
    if proofs is None:
        return done("not_proved", "No proofs file.")
    # The runner cuts proofs.json to fit storage, so its own count is the better guide when it has one.
    counted = meta.get("proofsBytes")
    if len(proofs) > MAX_PROOFS_BYTES or (type(counted) is int and counted > MAX_PROOFS_BYTES):
        return done("not_proved", f"The proofs file is too large: over {MAX_PROOFS_BYTES:,} bytes.")
    path = folder / "proofs.json"
    path.write_bytes(proofs)
    open_goal = answer["pinned"].endswith(GOAL_MARKER)
    report = check_isolated(path, answer["theorem"], open_goal) if open_goal else check_isolated(path, answer["theorem"])
    if report is None:
        return done("not_proved", "The certificate check went over its limits.")
    if "unreadable" in report:
        return done("not_proved", f"The proofs file could not be read: {report['unreadable']}.")
    if "untrusted" in report:
        return done("not_proved", report["untrusted"])
    if report["problems"]:
        return done("not_proved", "The certificate checker refused the proof: " + "; ".join(report["problems"]))

    found, name = report["found"], answer["theorem"]
    if not found:  # The same words as judge.py.
        return done(
            "not_proved",
            f"The proofs file has no theorem named {name!r}. The answer must prove it for every case, "
            "with unknowns, so that its proof can be written down. A theorem that only returns True shows nothing.",
        )
    for one in found:
        if one["complete"] and normal(one["text"]) == answer["pinned"]:
            return done(
                "proved",
                "The certificate checks, and it proves exactly the pinned statement.",
                fingerprint=one["fingerprint"],
            )
    return done(  # A text the child cut is longer than the API takes, so shorten() marks the cut.
        "not_proved",
        different_statement(answer["pinned"], found[0]["text"]),
        instead=found[0]["text"],
    )


def wall_ms_of(meta: dict) -> int | None:
    """meta.json's wallMs, if it is a whole number of milliseconds that the API takes."""
    value = meta.get("wallMs")
    return value if type(value) is int and 0 <= value <= MAX_WALL_MS else None


def never_ran(meta: dict) -> bool:
    """Whether this answer's meta.json says its code never started: an `infra` code and `"started": false`,
    which the runner writes only when the answer's own container was never launched (protocol 4.2). A runner
    that does not say counts as started, so the try counts. read_meta() has checked that it is this answer's."""
    return meta.get("infra") is not None and meta.get("started") is False


def read_meta(body: bytes, answer: dict) -> dict | None:
    """meta.json as the runner writes it (protocol 4.2), or None if it is not that."""
    if len(body) > META_BYTES:
        return None
    try:
        meta = json.loads(body.decode("utf-8"))
    except ValueError:
        return None
    if not isinstance(meta, dict) or meta.get("v") != 1:
        return None
    # Outputs of another answer, or of another attempt at this one, are not this answer's.
    if meta.get("submission") != answer["id"] or meta.get("attempt") != answer["attempt"]:
        return None
    return meta


# --- The certificate check, in a child process. ---


def check_isolated(path: Path, theorem: str, open_goal: bool = False) -> dict | None:
    """Run --check-one in a child process. None if it went over its limits: killed, crashed or too slow."""
    command = [sys.executable, str(Path(__file__).resolve()), "--check-one", str(path), f"--theorem={theorem}"]
    if open_goal:
        command.append("--open-goal")
    try:
        child = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,  # It may quote the proofs file, which must not reach the job's log.
            cwd=path.parent,
            timeout=CHECK_WALL_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None  # subprocess.run has killed it.
    if child.returncode != 0:
        return None
    try:
        report = json.loads(child.stdout)
    except ValueError:
        return None
    return report if is_report(report) else None


def is_report(report: object) -> bool:
    """Whether a child's answer has the shape that check_one prints."""
    if not isinstance(report, dict):
        return False
    if set(report) == {"unreadable"}:
        error = report["unreadable"]
        return isinstance(error, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,80}", error) is not None
    if set(report) == {"untrusted"}:
        return isinstance(report["untrusted"], str) and 0 < len(report["untrusted"]) <= 1_000
    if set(report) != {"problems", "found"} or not isinstance(report["problems"], list):
        return False
    if not isinstance(report["found"], list) or not all(isinstance(p, str) for p in report["problems"]):
        return False
    for one in report["found"]:
        if not isinstance(one, dict) or set(one) != {"text", "complete", "fingerprint"}:
            return False
        if not isinstance(one["text"], str) or type(one["complete"]) is not bool:
            return False
        if not isinstance(one["fingerprint"], str) or not re.fullmatch(r"[0-9a-f]{64}", one["fingerprint"]):
            return False
    return True


def check_one(path: Path, theorem: str, open_goal: bool = False) -> int:
    """The child: check one proofs.json under hard limits and print a small JSON report.

    Prints {"unreadable": <error>} if the file cannot be read, {"untrusted": <reason>} if a theorem
    of that name has a text that cannot be trusted, or else {"problems": [...], "found": [...]}
    with, for each theorem of that name, its text as certificates.py prints it and its fingerprint.
    """
    limit_myself()
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
        checked = certificates.check(data)
        if checked.problems:
            problems = [problem[:MAX_PROBLEM_CHARS] for problem in checked.problems[:MAX_PROBLEMS]]
            report: dict = {"problems": problems, "found": []}
        else:
            report = read_theorem(theorem, data, checked, open_goal)
    except MemoryError:
        raise  # Over the limit: the parent sees the crash.
    except Exception as error:  # Untrusted input: any failure to read it is a refusal, as in judge.py.
        report = {"unreadable": type(error).__name__}
    print(json.dumps(report))
    return 0


def limit_myself() -> None:
    """Hard limits for the child, which reads untrusted data. Not every OS allows a memory limit."""
    lower(resource.RLIMIT_CPU, CHECK_CPU_SECONDS, CHECK_CPU_SECONDS + 1)
    lower(resource.RLIMIT_CORE, 0, 0)
    try:
        lower(resource.RLIMIT_AS, CHECK_MEMORY_BYTES, CHECK_MEMORY_BYTES)
    except (ValueError, OSError):
        pass  # macOS refuses it. The CPU limit and the parent's wall clock still stop the child.


def lower(kind: int, soft: int, hard: int) -> None:
    """Set a limit, never above the hard limit that is already there."""
    _, most = resource.getrlimit(kind)
    if most != resource.RLIM_INFINITY:
        soft, hard = min(soft, most), min(hard, most)
    resource.setrlimit(kind, (soft, hard))


def read_theorem(theorem: str, data: dict, checked: certificates.Checked, open_goal: bool = False) -> dict:
    """The child's report on a file that checks: each theorem of this name, its text and fingerprint.

    If the text of any of them cannot be trusted, the report says why instead, and nothing else.
    """
    found = []
    # check() lists the theorems of a file that checks in the file's order, one for each entry.
    for entry, (name, shown) in zip(data["theorems"], checked.theorems, strict=True):
        if name != theorem:
            continue
        why = distrust(name, data, entry, shown)
        if why is not None:
            return {"untrusted": why}
        if len(found) < MAX_FOUND:
            goal = render_goal(name, data, entry) if open_goal else None
            text = goal or render(name, shown)
            found.append(
                {
                    "text": text[:MAX_TEXT_CHARS],
                    "complete": len(text) <= MAX_TEXT_CHARS,
                    "fingerprint": fingerprint(data, entry),
                }
            )
    return {"problems": [], "found": found}


def distrust(name: str, data: dict, theorem: dict, shown: list[list[str]]) -> str | None:
    """Why a theorem's text cannot be trusted, in plain words. None if it can.

    The judge compares the text that certificates.py prints with the pinned statement, so the text
    may hold nothing that the checker did not check:
    - Each name that is printed as it is must be plain: the theorem's, and in each statement the
      theorem shows, those of the unknowns and of the whole unknowns. Two unknowns of a statement
      never have the same name.
    - No line has a control character, such as a line break.
    - Each statement the theorem shows or builds on concludes something: a claim in `always` or in
      `goal`, which is where every rule of certificates.py but one keeps what it shows. "tells" keeps
      it in `endings`, the answers that a method may give.
    """
    statements = data["statements"]
    if not is_plain(name, MAX_THEOREM_NAME_CHARS):
        return not_plain(f"the theorem is named {name!r:.100}", MAX_THEOREM_NAME_CHARS)
    for number in theorem["shows"]:
        seen: set[str] = set()
        for atom in statements[number]["atoms"]:
            one = printed_name(atom)
            if one is None:
                continue
            if not is_plain(one):
                return not_plain(f"an unknown is named {one!r:.60}")
            if one in seen:
                return not_plain(f"two unknowns are named {one!r:.60}")
            seen.add(one)
    if not all(line.isprintable() for lines in shown for line in lines):
        return "The certificate's statement has a control character in a line, so it cannot be trusted."
    for number in closure(data, theorem):
        statement = statements[number]
        if not (has_claims(statement, "always") or has_claims(statement, "goal") or tells_something(statement)):
            return f"The certificate has a statement that concludes nothing: a {statement['rule']} statement with no claim."
    return None


def not_plain(what: str, most: int = MAX_NAME_CHARS) -> str:
    return (
        f"The certificate uses a name that is not plain text, so its statement cannot be trusted: {what}. "
        f"A name has letters, digits and _, single spaces between words, and at most {most} characters."
    )


def is_plain(name: object, most: int = MAX_NAME_CHARS) -> bool:
    return isinstance(name, str) and len(name) <= most and PLAIN_NAME.fullmatch(name) is not None


def printed_name(atom: object) -> object:
    """The name certificates.py prints for an atom, as _read_atoms reads it: an unknown's or a whole unknown's."""
    if isinstance(atom, dict):
        if "name" in atom:
            return atom["name"]
        if "whole" in atom:
            return atom["whole"]
    return None


def has_claims(statement: dict, word: str) -> bool:
    return isinstance(statement.get(word), list) and len(statement[word]) > 0


def tells_something(statement: dict) -> bool:
    """Whether this is a `tells` statement in which each answer says something."""
    endings = statement.get("endings")
    return (
        statement.get("rule") == "tells"
        and isinstance(endings, list)
        and bool(endings)
        and all(
            isinstance(one, dict)
            and isinstance(one.get("says"), list)
            and bool(one["says"])
            and all(has_claims(part, "goal") or has_claims(part, "always") for part in one["says"])
            for one in endings
        )
    )


def closure(data: dict, theorem: dict) -> list[int]:
    """The statements a theorem shows and every one they build on, in the file's order."""
    statements = data["statements"]
    keep: set[int] = set()
    waiting = list(theorem["shows"])
    while waiting:
        number = waiting.pop()
        if number not in keep:
            keep.add(number)
            waiting.extend(built_on(statements[number], len(statements)))
    return sorted(keep)


def fingerprint(data: dict, theorem: dict) -> str:
    """Protocol 5.2: the sha256 of the canonical JSON of one theorem's certificate.

    proofs.json keeps all proofs in one list, `statements`, and a theorem's entry names the ones it
    shows. Its certificate is {"name", "shows", "statements"}: those statements and every one they
    build on (through a `use` or `kept` step, or a link of `joined`), in the file's order, with each
    statement number rewritten to its place in that list. So a proof has the same fingerprint
    wherever it sits in the file and whatever else the file holds. The entry's `file`, a path on the
    runner, is left out.
    """
    order = closure(data, theorem)
    place = {number: index for index, number in enumerate(order)}
    entry = {
        "name": theorem["name"],
        "shows": [place[number] for number in theorem["shows"]],
        "statements": [renumbered(data["statements"][number], place) for number in order],
    }
    canonical = json.dumps(entry, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def used(node: object) -> int | None:
    """The statement that a node names, if it is a step or a link that uses one: None otherwise."""
    if (
        isinstance(node, list)
        and len(node) > 1
        and isinstance(node[0], str)
        and NAMING_STEPS.get(node[0]) == len(node)
        and type(node[1]) is int
    ):
        return node[1]
    if isinstance(node, dict) and type(node.get("statement")) is int:
        return node["statement"]
    return None


def built_on(statement: object, count: int) -> set[int]:
    """The numbers of the statements that one statement uses. Anything that looks like a use counts."""
    found: set[int] = set()
    waiting = [statement]
    while waiting:
        node = waiting.pop()
        number = used(node)
        if number is not None and 0 <= number < count:
            found.add(number)
        if isinstance(node, list):
            waiting.extend(node)
        elif isinstance(node, dict):
            waiting.extend(node.values())
    return found


def renumbered(node: object, place: dict[int, int]) -> object:
    """A copy of a statement, with each statement number it uses changed to its place in the certificate."""
    number = used(node)
    if isinstance(node, list):
        copy = [renumbered(one, place) for one in node]
        if number in place:
            copy[1] = place[number]
        return copy
    if isinstance(node, dict):
        copy = {key: renumbered(value, place) for key, value in node.items()}
        if number in place:
            copy["statement"] = place[number]
        return copy
    return node


# --- The batch. ---


def self_check(folder: Path) -> bool:
    """Whether the checker runs here at all: an empty proofs file checks, and has nothing in it."""
    path = folder / "empty.json"
    path.write_text(json.dumps({"format": certificates.FORMAT, "theorems": [], "statements": []}), encoding="utf-8")
    return check_isolated(path, "nothing") == {"problems": [], "found": []}


def short(answer_id: str) -> str:
    """The start of an id, safe to print."""
    return re.sub(r"[^A-Za-z0-9_-]", "?", answer_id[:8])


def judge_safely(answer: dict, folder: Path) -> dict:
    """Decide one answer. Whatever goes wrong in the judge is never the answer's fault."""
    try:
        return judge(answer, folder)
    except DownloadFailed:
        return verdict(answer, "infra_error", f"The judge could not download this answer's outputs. {NOT_THEIR_FAULT}")
    except Exception as error:  # Never print its message: it may hold a URL.
        print(f"{short(answer['id'])} judge error: {type(error).__name__}")
        return verdict(answer, "infra_error", f"The judge failed on this answer. {NOT_THEIR_FAULT}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--inputs", type=Path, help="the judge inputs (protocol 4.3)")
    parser.add_argument("--out", type=Path, help="where to write the verdicts (protocol 4.4)")
    parser.add_argument("--check-one", type=Path, metavar="PROOFS", help="used by the judge itself: check one proofs.json")
    parser.add_argument("--theorem", help="with --check-one: the theorem to look for")
    parser.add_argument("--open-goal", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.check_one is not None:
        if args.theorem is None:
            parser.error("--check-one needs --theorem")
        return check_one(args.check_one, args.theorem, args.open_goal)
    if args.inputs is None or args.out is None:
        parser.error("--inputs and --out are needed")

    try:
        answers, spec = read_inputs(args.inputs)
    except (OSError, ValueError) as error:
        print(f"The judge inputs cannot be read ({type(error).__name__}): {error}. Nothing was judged.")
        return 2
    # The certificate format and its checks change between totum commits: judge with the one the
    # runner used, or not at all. judge.yml installs exactly that spec; this makes sure of it.
    installed = installed_totum()
    why = wrong_totum(spec, installed)
    if why is not None:
        print(why, file=sys.stderr)
        return 3
    print(f"Judging {len(answers)} answers with totum {installed[:12]}.")
    verdicts = []
    with tempfile.TemporaryDirectory(prefix="batch-judge-") as work:
        if answers and not self_check(Path(work)):
            print("The certificate checker does not run here. Nothing was judged.")
            return 2
        for number, answer in enumerate(answers):
            folder = Path(work) / str(number)
            folder.mkdir()
            verdicts.append(judge_safely(answer, folder))
            print(f"{short(answer['id'])} {verdicts[-1]['result']}")

    part = args.out.with_name(args.out.name + ".part")
    # The whole file is the body of one POST: UTF-8 as it is (an emoji is 4 bytes, not 12) and no spaces.
    part.write_text(json.dumps({"verdicts": verdicts}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(part, args.out)
    counts = ", ".join(f"{result} {sum(v['result'] == result for v in verdicts)}" for result in RESULTS)
    print(f"{len(verdicts)} verdicts: {counts}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
