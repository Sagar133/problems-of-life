#!/usr/bin/env python3
"""pol: send an answer to Problems of Life, and follow it.

One file. Python 3.9 or newer, standard library only. Signing needs ssh-keygen from OpenSSH 8.1 or newer.

    pol setup [--handle H] [--key PATH] [--api URL]   save your settings, check your key is on GitHub
    pol check <problem-id> <path>... [--entry NAME] [--root DIR] [--python PATH]
                                                      run totum on an answer, as the checker will
    pol submit <problem-id> <path>... [--entry NAME] [--root DIR] [--agent A] [--model M]
    pol status <id-or-receipt-number> [--log]
    pol propose --title T --body-file F [--tag X]...  send a problem for review on the site
    pol formalize <c-id> <problem.totum.py> --scope S --topic T
                                                      send a formalization of an approved proposed problem
    pol formalizations <c-id>                         your formalizations of it, with their status
    pol problems [--sort S] [--query Q]               list problems; pol show <id> reads one
    pol bounties [id]                                 the largest bounty pools, or one problem's
    pol votes [id]                                    upvotes on every problem, or on one
    pol answers <problem-id>                          the answers sent to a problem
    pol leaderboard | pol profile [handle]            the ranking, and one person's page
    pol proposals [c-id]                              proposed problems, and the status of one
    pol version

What is sent: a short manifest (handle, agent, model, time, nonce, problem, file name, size and
sha256), its SSH signature, and the answer file. An answer of several files (a path may be a file, a
folder or a quoted glob) goes as manifest version 2: the entry the checker runs, then every file's name,
size and sha256. The private key never leaves this computer:
ssh-keygen signs here. pol propose sends the problem's title, text and tags with a manifest of its own;
pol formalize sends a program, its scope and topic with another.
The format is docs/answer-protocol.md in tinyhumansai/problems-of-life.

Settings live in $XDG_CONFIG_HOME/pol/ (default ~/.config/pol/). POL_API, POL_HANDLE, POL_KEY,
POL_AGENT and POL_MODEL override them. Exit codes: 0 ok, 1 failure, 2 usage error.
"""

from __future__ import annotations

import argparse
import ast
import base64
import contextlib
import email.utils
import glob
import hashlib
import http.client
import inspect
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

if sys.version_info < (3, 9):
    sys.exit("pol needs Python 3.9 or newer.")

VERSION = "2.0.0"
PROTOCOL = 2  # the newest manifest pol writes; one file still goes as version 1
DEFAULT_API = "https://api.problemsoflife.xyz"
DEFAULT_KEY = "~/.ssh/id_ed25519"
GITHUB_KEYS_URL = "https://github.com/{handle}.keys"
NAMESPACE = "problems-of-life-submit"
# A problem proposed with pol has its own manifest and namespace (docs/answer-protocol.md, section 9).
PROBLEM_NAMESPACE = "problems-of-life-problem"
PROPOSALS_NAMESPACE = "problems-of-life-proposals"
PROPOSALS_FIRST_LINE = "problems-of-life proposals v1"
PROBLEM_FIRST_LINE = "problems-of-life problem v1"
MAX_PROBLEM_BYTES = 120_000
# A formalization sent with pol, and the signed read of one's own (docs/answer-protocol.md, 9.7 and 9.8).
FORMALIZATION_NAMESPACE = "problems-of-life-formalization"
FORMALIZATIONS_NAMESPACE = "problems-of-life-formalizations"
FORMALIZATION_FIRST_LINE = "problems-of-life formalization v1"
FORMALIZATIONS_FIRST_LINE = "problems-of-life formalizations v1"
FORMALIZATION_TOPICS = ("physics", "chemistry", "astronomy", "quantum")
MAX_FORMALIZATION_BYTES = 60_000
MAX_PROGRAM_BYTES = 16_384
TAG = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
FIRST_LINE = "problems-of-life submission v1"
FIRST_LINE_V2 = "problems-of-life submission v2"
FILES_HASH_HEAD = "problems-of-life files v2\n"  # what the files hash starts with (docs/answer-protocol.md, 1.1)
DEFAULT_ENTRY = "problem.totum.py"

# The grammar of docs/answer-protocol.md, section 1. Always used with fullmatch.
HANDLE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
PROBLEM_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
FILE_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}\.totum\.py")
# A version 2 name (1.1): 1 to 8 of these parts joined by /, at most 200 bytes, ending in .totum.py.
NAME_PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")
OLD_SUFFIX = ".chem.py"  # what programs ended in before totum 3ae335d, which refuses it
HEX64 = re.compile(r"[0-9a-f]{64}")
NONCE = re.compile(r"[0-9a-f]{32}")
TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
SUBMISSION_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
RECEIPT_NUMBER = re.compile(r"[0-9]{1,15}")

MAX_FILE_BYTES = 262_144
MAX_BODY_BYTES = 300_000  # the most a server takes for one file (docs/answer-protocol.md, 2.2): 413 above
MAX_MANIFEST_BYTES = 4096
# Version 2, several files (docs/answer-protocol.md, 1.1 and 2.2).
MAX_FILES = 32
MAX_TOTAL_BYTES = 524_288
MAX_NAME_BYTES = 200
MAX_NAME_PARTS = 8
MAX_MANIFEST_V2_BYTES = 16_384
MAX_BODY_V2_BYTES = 1_000_000
MAX_LABEL = 100
MAX_REPLY_BYTES = 16 * 1024 * 1024
RETRY_DELAYS = (1, 3, 9)  # seconds to wait before each retry of the same request
NOT_WORTH_RETRYING = {"closed", "busy"}  # 503s that last far longer than the retries wait
KEY_TYPES = {"ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521", "ssh-rsa"}
# The checker's limits when a problem does not give its own (docs/answer-protocol.md, 4.1).
LIMITS = {"cpuSeconds": 300, "wallSeconds": 900, "memoryMb": 2048, "proofsBytes": 5_000_000, "logBytes": 1_000_000}
CERTIFICATE_CPU_SECONDS = 20  # the judge refuses a certificate check that takes longer (4.4)
CERTIFICATE_WALL_SECONDS = 120
LOG_TAIL_CHARS = 3000
POSIX = os.name == "posix"

HINTS = {
    "unknown_key": "Run pol setup to check that your key is listed on GitHub.",
    "bad_signature": "Run pol setup to check your key, then send the answer again.",
    "stale_request": "Check that this computer's clock is right, then send the answer again.",
}
STATUS_WORDS = {
    "pending": "waiting to be checked",
    "claimed": "being checked now",
    "proved": "proved",
    "not_proved": "not proved",
    "error": "error: the check could not run, and a person will look at it",
}
CREDIT_WORDS = {
    "first_proof": "first proof",
    "also_proved": "also proved (an earlier answer proved it first)",
    "duplicate_proof": "duplicate proof (the same certificate as an earlier answer)",
    "pipeline_test": "none, as this problem is a pipeline test",
    "none": "none",
}

# Runs totum exactly as the `totum` command does, with the arguments that follow -c.
RUN_TOTUM = "import sys; from totum.cli import main; sys.argv[0]='totum'; sys.exit(main())"

# Says whether totum can be imported, and which commit of it is installed.
PROBE = """
import json
found = {"ok": False}
try:
    import totum.certificates, totum.cli
    found["ok"] = True
except Exception as error:
    found["error"] = type(error).__name__ + ": " + str(error)
try:
    from importlib import metadata
    dist = metadata.distribution("totum")
    found["version"] = dist.version
    origin = json.loads(dist.read_text("direct_url.json") or "{}")
    found["commit"] = (origin.get("vcs_info") or {}).get("commit_id")
except Exception:
    pass
print(json.dumps(found))
"""

GOAL_MARKER = "\n  # Totum open goal v1"


def canonical_goal(certificates, name, raw):
    """Render a checked open-goal statement independent of proof atom numbering."""
    from dataclasses import replace
    from functools import lru_cache
    import re

    if raw["rule"] not in ("numbers", "lasts", "happens", "joined", "reaches", "tells") or raw.get("events"):
        return None
    statement = certificates._read_statement(raw)
    # What a method may answer (totum's tells). A totum from before it has no such statements.
    endings = getattr(statement, "endings", [])
    # What the printing leaves out or does not renumber makes the statement another one. A plain `joined`
    # (`joined([...], rates, start=, always=, throughout=)`) has no limits and no goal to wait for, and it
    # says that at once; one that waited (it built on `happens`), settled, or has `once` prints differently.
    if (statement.limits or statement.each or statement.large or statement.varies or statement.grows is not None
            or statement.time is not None or (statement.rule == "joined" and (statement.goal or not statement.at_once))):
        return None
    atoms = statement.atoms
    names = [atom.name for atom in atoms if atom.kind == "unknown"]
    if (any(atom.above is not None for atom in atoms) or len(set(names)) != len(names)
            or any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?: [A-Za-z0-9_]+)*", name)
                   or len(name) > 40 for name in names)):
        return None

    def remap_formula(poly, atom_key):
        mapped = {}
        for term, value in poly.items():
            powers = {}
            for n, power in term:
                atom = atom_key(n)
                powers[atom] = powers.get(atom, 0) + power
            monomial = tuple(sorted(powers.items()))
            mapped[monomial] = mapped.get(monomial, 0) + value
        return {term: value for term, value in mapped.items() if value}

    def terms_key(poly):
        return tuple(sorted(remap_formula(poly, key).items()))

    @lru_cache(maxsize=None)
    def key(index):
        atom = atoms[index]
        if atom.kind in ("unknown", "pi"):
            return (atom.kind, atom.name)
        if atom.kind in ("root", "inverse"):
            return (atom.kind, terms_key(atom.of))
        # A definite integral by the fundamental theorem (totum's integral): F(end) - F(start) of an exhibited F.
        # Integrals by parts, windows and the size of a wave print or behave otherwise, and stay refused.
        if (atom.kind == "integral" and atom.by is not None and atom.against is None and not atom.wave
                and not atom.opaque):
            # The printer uses these fields. Antiderivatives that differ by a constant give the same integral.
            return (atom.kind, key(atom.by), terms_key(atom.of),
                    terms_key(atom.at_from.get(atom.by, {})), terms_key(atom.at_to.get(atom.by, {})))
        raise ValueError("unsupported goal atom")

    # A certificate also has the atoms that only its proofs use, such as e to a power. They are in no words, so
    # they are left out here: what is proved does not depend on how.
    said = [poly for _, poly in [*statement.given, *statement.always, *statement.start, *statement.throughout,
                                 *statement.goal, *(claim for one in endings for part in one.says
                                                    for claim in [*part.goal, *part.always])]]
    waiting = [*statement.rates, *statement.fixed, *(n for one in endings for n in one.some),
               *(n for one in endings for part in one.says for n in part.each),
               *(n for poly in [*said, *statement.rates.values()] for term in poly for n, _ in term)]
    used = set()
    while waiting:
        index = waiting.pop()
        if index not in used:
            used.add(index)
            atom = atoms[index]
            polys = [atom.of]
            if atom.kind == "integral":
                # An integral also names its variable, and has the formulas of its antiderivative and ends.
                waiting.extend(n for n in [atom.by] if n is not None)
                polys += [atom.value, atom.antiderivative]
                for found in (atom.rates, atom.at_from, atom.at_to):
                    waiting.extend(found)
                    polys += found.values()
            waiting.extend(n for poly in polys for term in poly for n, _ in term)
    try:
        sorted_atoms = sorted(used, key=key)
    except (ValueError, RecursionError):
        return None
    order = []
    by = {}
    integral_indices = {}
    for index in sorted_atoms:
        if atoms[index].kind == "integral":
            canonical_index = integral_indices.setdefault(key(index), len(order))
        else:
            canonical_index = len(order)
        by[index] = canonical_index
        if canonical_index == len(order):
            order.append(index)

    def formula(poly):
        return remap_formula(poly, by.__getitem__)

    def claims(values):
        return [(op, formula(poly)) for op, poly in values]

    def ending(one):
        says = [replace(part, each={by[n] for n in part.each}, goal=claims(part.goal), always=claims(part.always))
                for part in one.says]
        return replace(one, some={by[n] for n in one.some}, says=says)

    def ends(found):
        return {by[n]: formula(poly) for n, poly in found.items()}

    def renumbered(atom):
        if atom.kind != "integral":
            return replace(atom, of=formula(atom.of))
        return replace(atom, of=formula(atom.of), value=formula(atom.value), by=by[atom.by],
                       antiderivative=formula(atom.antiderivative), rates=ends(atom.rates),
                       at_from=ends(atom.at_from), at_to=ends(atom.at_to))

    stable = replace(statement,
                     atoms=[renumbered(atoms[n]) for n in order],
                     given=claims(statement.given), always=claims(statement.always),
                     start=claims(statement.start), throughout=claims(statement.throughout),
                     goal=claims(statement.goal), rates={by[n]: formula(v) for n, v in statement.rates.items()},
                     fixed={by[n] for n in statement.fixed},
                     **({"endings": [ending(one) for one in endings]} if endings else {}))
    return name + "\n" + "\n".join("  " + line for line in certificates.in_words(stable)) + GOAL_MARKER


def canonical_goals(certificates, name, raws):
    """Render an open goal of one or more parts: each part as canonical_goal does, sorted, one per block.

    A program may state several goals (`return show(a) and show(b)`); a proof shows each of them. The parts
    are sorted, so neither the order in which they were written nor the order of the proof matters. With one
    part the text is exactly canonical_goal's, so goals pinned before stay as they were.
    """
    parts = [canonical_goal(certificates, name, raw) for raw in raws]
    if not parts or any(part is None for part in parts) or len(set(parts)) != len(parts):
        return None
    return "\n".join(sorted(parts))


# Checks proofs.json with totum's standalone certificate checker, as the judge does, and writes what
# it found to a file: the problems, and each theorem with what it shows.
CHECK_CERTIFICATE = """
import json, sys
from totum import certificates
with open(sys.argv[1], encoding="utf-8") as source:
    data = json.load(source)
checked = certificates.check(data)
theorems = [[str(name), [[str(line) for line in lines] for lines in shown]] for name, shown in checked.theorems]
with open(sys.argv[2], "w", encoding="utf-8") as out:
    goals = []
    if sys.argv[3] and not checked.problems:
        for entry, (name, _) in zip(data["theorems"], checked.theorems):
            if name == sys.argv[4] and entry["shows"]:
                result = canonical_goals(certificates, name, [data["statements"][n] for n in entry["shows"]])
                if result:
                    goals.append(result)
    json.dump({"problems": [str(problem) for problem in checked.problems], "theorems": theorems, "goals": goals}, out)
"""


class Failure(Exception):
    """Stop with a plain message. Code 1 is a failure, code 2 a usage error."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def usage(message: str) -> Failure:
    return Failure(message, 2)


class NetworkError(Exception):
    """No HTTP answer at all: the connection failed, was cut, or timed out."""


def say(text: str = "") -> None:
    print(text, flush=True)


def warn(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def pause(seconds: float) -> None:
    time.sleep(seconds)


_UNPRINTABLE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean(text: object) -> str:
    """Text from the server or from a log, safe to print: no terminal control characters."""
    return _UNPRINTABLE.sub("?", str(text).replace("\r\n", "\n").replace("\r", "\n"))


# --- Settings and saved submissions. ---


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME", "")
    return (Path(base) if os.path.isabs(base) else Path.home() / ".config") / "pol"


def config_path() -> Path:
    return config_dir() / "config.json"


def submissions_path() -> Path:
    return config_dir() / "submissions.json"


def proposals_path() -> Path:
    return config_dir() / "proposals.json"


def read_json(path: Path) -> dict:
    """A JSON object from one of pol's files, or {} when there is no file yet."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise Failure(f"Could not read {path}: {error.strerror or error}.")
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise Failure(f"{path} is not a JSON object. Fix it or move it away, then try again.")
    return data


def write_private_json(path: Path, data: dict) -> None:
    """Replace a file in one step. Only this user can read it (mode 0600)."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2, ensure_ascii=False)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


@contextlib.contextmanager
def locked(path: Path):
    """Hold a lock while a file is read and rewritten, so two pol commands cannot lose an entry."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:  # Windows: no lock.
        yield
        return
    handle = os.open(str(path) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        os.close(handle)  # Closing it releases the lock.


def settings(given: dict | None = None) -> dict:
    """handle, key and api: from the given values, else POL_HANDLE, POL_KEY and POL_API, else the
    saved config, else the defaults."""
    saved = read_json(config_path())
    found = {}
    for name, variable, default in (("handle", "POL_HANDLE", None), ("key", "POL_KEY", DEFAULT_KEY),
                                    ("api", "POL_API", DEFAULT_API)):
        value = ((given or {}).get(name) or "").strip() or os.environ.get(variable, "").strip()
        if not value and isinstance(saved.get(name), str):
            value = saved[name].strip()
        found[name] = value or default
    return found


def api_base(url: str) -> str:
    """The API's address without a trailing slash. Only http and https."""
    url = url.strip().rstrip("/")
    try:
        parts = urllib.parse.urlsplit(url)
        good = parts.scheme in ("http", "https") and bool(parts.hostname) and not parts.username
        good = good and not parts.query and not parts.fragment
    except ValueError:
        good = False
    if not good:
        raise usage(f"The API address must look like {DEFAULT_API}, not {url!r}. Set it with pol setup --api or POL_API.")
    return url


def load_submissions() -> dict:
    return {key: value for key, value in read_json(submissions_path()).items() if isinstance(value, dict)}


def save_submission(submission_id: str, record: dict) -> None:
    """Add or update one submission in submissions.json. A read token already saved is kept."""
    path = submissions_path()
    with locked(path):
        records = read_json(path)
        old = records.get(submission_id) if isinstance(records.get(submission_id), dict) else {}
        if not record.get("readToken") and old.get("readToken"):
            record = {**record, "readToken": old["readToken"]}
        records[submission_id] = {**old, **record}
        write_private_json(path, records)


# --- HTTP. ---


class Reply:
    """An HTTP answer, whatever its status."""

    def __init__(self, status: int, headers, body: bytes) -> None:
        self.status, self.headers, self.body = status, headers, body

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8"))
        except ValueError:
            return None

    def code(self) -> str:
        """The API's error code, such as "rate_limited", or ""."""
        data = self.json()
        code = data.get("error") if isinstance(data, dict) else None
        return code if isinstance(code, str) else ""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect from the API: an answer or a read token goes only where it was sent."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_API = urllib.request.build_opener(_NoRedirects)
_WEB = urllib.request.build_opener()


def _why(error: BaseException) -> str:
    reason = getattr(error, "reason", None)
    if isinstance(error, ssl.SSLCertVerificationError) or isinstance(reason, ssl.SSLCertVerificationError):
        return ("the server's certificate could not be verified. With Python from python.org on macOS, "
                "run 'Install Certificates.command' in its folder")
    if isinstance(reason, BaseException):
        error = reason
    elif isinstance(error, urllib.error.URLError) and isinstance(reason, str) and reason.strip():
        return reason.strip()
    return str(error).strip() or type(error).__name__


def request(method: str, url: str, *, body: bytes | None = None, token: str | None = None,
            timeout: float = 30, follow_redirects: bool = False) -> Reply:
    """One HTTP request. Any HTTP status comes back as a Reply; no answer at all raises NetworkError."""
    headers = {"Accept": "application/json", "User-Agent": f"pol/{VERSION}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    opener = _WEB if follow_redirects else _API
    try:
        try:
            response = opener.open(urllib.request.Request(url, data=body, headers=headers, method=method), timeout=timeout)
        except urllib.error.HTTPError as error:  # An HTTP error is an answer too.
            response = error
        with response:
            status = response.code if isinstance(response, urllib.error.HTTPError) else response.status
            data = response.read(MAX_REPLY_BYTES + 1)
    except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
        raise NetworkError(_why(error)) from None
    if len(data) > MAX_REPLY_BYTES:
        raise NetworkError("the answer was too large")
    return Reply(status, response.headers, data)


def _origin(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def send(method: str, url: str, **options) -> Reply:
    """request(), tried again after 1, 3 and 9 seconds when there is no answer or a server error.
    The same bytes go every time: a retried answer is the same answer, with the same nonce."""
    delays = list(RETRY_DELAYS)
    while True:
        try:
            reply = request(method, url, **options)
        except NetworkError as error:
            if not delays:
                raise
            trouble = f"No answer from {_origin(url)} ({error})."
        else:
            if reply.status < 500 or reply.code() in NOT_WORTH_RETRYING or not delays:
                return reply
            trouble = f"{_origin(url)} had a problem (HTTP {reply.status})."
        delay = delays.pop(0)
        warn(f"{trouble} Trying again in {delay} s.")
        pause(delay)


def api_error(reply: Reply) -> str:
    """The API's own words for an error, with its code and the HTTP status."""
    data = reply.json()
    message = data.get("message") if isinstance(data, dict) else None
    code = clean(reply.code())
    if 300 <= reply.status < 400:
        where = clean(reply.headers.get("Location") or "another address")
        return (f"The server answered HTTP {reply.status}, a redirect to {where}. pol does not follow redirects: "
                "set the API address to the right one with pol setup --api or POL_API.")
    if isinstance(message, str) and message.strip():
        return f"{clean(message.strip())} ({code + ', ' if code else ''}HTTP {reply.status})"
    return f"The server answered HTTP {reply.status}{' (' + code + ')' if code else ''}."


def retry_after(value: str | None) -> int | None:
    """Seconds to wait, from a Retry-After header: a number of seconds or an HTTP date."""
    value = (value or "").strip()
    if RECEIPT_NUMBER.fullmatch(value):
        return int(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0, int((when - datetime.now(timezone.utc)).total_seconds()))


def wait_words(seconds: int | None) -> str:
    if seconds is None:
        return "later"
    if seconds < 90:
        return f"in {seconds} second{'' if seconds == 1 else 's'}"
    if seconds < 90 * 60:
        return f"in about {round(seconds / 60)} minutes"
    return f"in about {round(seconds / 3600)} hours"


def fetch_problem(api: str, problem_id: str) -> dict:
    """GET /api/problems/{id}: its theorem, statement, statementSha256, open, totum (the totum spec) and limits."""
    try:
        reply = send("GET", f"{api}/api/problems/{problem_id}")
    except NetworkError as error:
        raise Failure(f"Could not reach {api}: {error}.")
    if reply.status == 404:
        raise Failure(f"There is no problem {problem_id} at {api}: {api_error(reply)}")
    if reply.status != 200:
        raise Failure(f"Could not read problem {problem_id}: {api_error(reply)}")
    data = reply.json()
    if not isinstance(data, dict):
        raise Failure(f"The answer about problem {problem_id} is not JSON. Is {api} the right address?")
    return data


# --- The manifest and its signature. ---


_ENDS = re.compile(r"^[\s﻿]+|[\s﻿]+$")  # what JavaScript's trim() removes, as the server checks


def label(value: str | None, what: str) -> str:
    """An agent or model name as the manifest takes it: trimmed, 1 to 100 characters, with no control
    character or line separator (the server's rule). Nothing to say is "unknown"."""
    text = _ENDS.sub("", value or "")
    if not text:
        return "unknown"
    if len(text) > MAX_LABEL:
        raise ValueError(f"The {what} name is {len(text)} characters long; the most is {MAX_LABEL}.")
    for character in text:
        if unicodedata.category(character) == "Cc" or character in "  ":
            raise ValueError(f"The {what} name has a character that cannot be printed: {ascii(character)}.")
    return text


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_nonce() -> str:
    return secrets.token_hex(16)


def file_name_for(path: str) -> str:
    """The file's own name when the protocol allows it, else problem.totum.py."""
    name = os.path.basename(path)
    return name if FILE_NAME.fullmatch(name) else "problem.totum.py"


def build_manifest(*, handle: str, agent: str | None, model: str | None, sent_at: str, nonce: str,
                   problem: str, statement_sha256: str, name: str, size: int, sha256: str) -> str:
    """The manifest of docs/answer-protocol.md, section 1. Raises ValueError when a field breaks its rule."""
    agent, model = label(agent, "agent"), label(model, "model")
    rules = (
        (HANDLE.fullmatch(handle or ""), f"{handle!r} is not a GitHub handle."),
        (TIME.fullmatch(sent_at or ""), f"The time {sent_at!r} is not UTC as YYYY-MM-DDTHH:MM:SSZ."),
        (NONCE.fullmatch(nonce or ""), "The nonce must be 32 lowercase hex characters."),
        (PROBLEM_ID.fullmatch(problem or ""), f"{problem!r} is not a problem id."),
        (HEX64.fullmatch(statement_sha256 or ""), "The statement sha256 must be 64 lowercase hex characters."),
        (FILE_NAME.fullmatch(name or ""), f"{name!r} is not an allowed file name."),
        (type(size) is int and 1 <= size <= MAX_FILE_BYTES, f"The file must be 1 to {MAX_FILE_BYTES} bytes."),
        (HEX64.fullmatch(sha256 or ""), "The file sha256 must be 64 lowercase hex characters."),
    )
    for ok, why in rules:
        if not ok:
            raise ValueError(why)
    lines = (
        FIRST_LINE,
        f"handle {handle}",
        f"agent {agent}",
        f"model {model}",
        f"time {sent_at}",
        f"nonce {nonce}",
        f"problem {problem} {statement_sha256}",
        f"file {name} {size} {sha256}",
    )
    text = "\n".join(lines) + "\n"
    if len(text.encode("utf-8")) > MAX_MANIFEST_BYTES:
        raise ValueError(f"The manifest is over {MAX_MANIFEST_BYTES} bytes.")
    return text


def renamed(name: str) -> str:
    """A name ending in the old .chem.py, with .totum.py in its place."""
    return name[: -len(OLD_SUFFIX)] + ".totum.py"


def name_problem(name: str) -> str | None:
    """Why a version 2 file name breaks the rules of docs/answer-protocol.md 1.1, or None."""
    if not isinstance(name, str) or not name:
        return "A file name is empty."
    if "\\" in name:
        return f"{name!r} has a backslash: names use / between folders."
    if name.startswith("/"):
        return f"{name!r} is an absolute path: names are relative to the answer's folder."
    if len(name.encode("utf-8")) > MAX_NAME_BYTES:
        return f"{name!r} is over {MAX_NAME_BYTES} bytes long."
    parts = name.split("/")
    if len(parts) > MAX_NAME_PARTS:
        return f"{name!r} is {len(parts)} folders deep; the most is {MAX_NAME_PARTS} parts."
    for part in parts:
        if part in ("", ".", ".."):
            return f"{name!r} has an empty, '.' or '..' part."
        if not NAME_PART.fullmatch(part):
            return (f"{name!r}: each part of a name is 1 to 100 letters, digits, '.', '_' or '-', and starts with a "
                    "letter, digit or '_'.")
    if name.endswith(OLD_SUFFIX):
        return f"Programs end in '.totum.py' now: rename {name!r} to {renamed(name)!r}."
    if not name.endswith(".totum.py"):
        return f"{name!r} does not end in '.totum.py'."
    return None


def check_names(names: list[str]) -> None:
    """Raise ValueError unless the names make a version 2 answer: 1 to 32 of them, each allowed, no two the
    same ignoring case, and none used both as a file and as a folder (docs/answer-protocol.md 1.1)."""
    if not 1 <= len(names) <= MAX_FILES:
        raise ValueError(f"An answer is 1 to {MAX_FILES} files; this one is {len(names)}.")
    for name in names:
        why = name_problem(name)
        if why:
            raise ValueError(why)
    seen: dict[str, str] = {}
    for name in names:
        other = seen.setdefault(name.lower(), name)
        if other != name or names.count(name) > 1:
            raise ValueError(f"{other!r} and {name!r} differ only in case (or are the same): every name must differ.")
    folders = {name.lower().rsplit("/", 1)[0] for name in names if "/" in name}
    folders = {"/".join(folder.split("/")[:end]) for folder in folders for end in range(1, folder.count("/") + 2)}
    for name in names:
        if name.lower() in folders:
            raise ValueError(f"{name!r} is used both as a file and as a folder.")


def files_lines(entry: str, files: list[tuple[str, int, str]]) -> str:
    """The manifest's entry line and file lines (sorted by name, byte order), each ending in a line break."""
    rows = sorted(files, key=lambda row: row[0].encode("utf-8"))
    return f"entry {entry}\n" + "".join(f"file {name} {size} {sha256}\n" for name, size, sha256 in rows)


def files_hash(entry: str, files: list[tuple[str, int, str]]) -> str:
    """The answer's files hash (docs/answer-protocol.md 1.1): SHA-256 of the head line, the entry line and the
    file lines, as they are in the manifest."""
    return hashlib.sha256((FILES_HASH_HEAD + files_lines(entry, files)).encode("utf-8")).hexdigest()


def build_manifest_v2(*, handle: str, agent: str | None, model: str | None, sent_at: str, nonce: str,
                      problem: str, statement_sha256: str, entry: str, files: list[tuple[str, int, str]]) -> str:
    """The version 2 manifest of docs/answer-protocol.md, section 1.1: files are (name, size, sha256).
    Raises ValueError when a field breaks its rule."""
    agent, model = label(agent, "agent"), label(model, "model")
    rules = (
        (HANDLE.fullmatch(handle or ""), f"{handle!r} is not a GitHub handle."),
        (TIME.fullmatch(sent_at or ""), f"The time {sent_at!r} is not UTC as YYYY-MM-DDTHH:MM:SSZ."),
        (NONCE.fullmatch(nonce or ""), "The nonce must be 32 lowercase hex characters."),
        (PROBLEM_ID.fullmatch(problem or ""), f"{problem!r} is not a problem id."),
        (HEX64.fullmatch(statement_sha256 or ""), "The statement sha256 must be 64 lowercase hex characters."),
    )
    for ok, why in rules:
        if not ok:
            raise ValueError(why)
    check_names([name for name, _, _ in files])
    for name, size, sha256 in files:
        if not (type(size) is int and 1 <= size <= MAX_FILE_BYTES):
            raise ValueError(f"{name} must be 1 to {MAX_FILE_BYTES:,} bytes.")
        if not HEX64.fullmatch(sha256 or ""):
            raise ValueError(f"The sha256 of {name} must be 64 lowercase hex characters.")
    total = sum(size for _, size, _ in files)
    if total > MAX_TOTAL_BYTES:
        raise ValueError(f"The files come to {total:,} bytes; an answer may be at most {MAX_TOTAL_BYTES:,}.")
    if entry not in [name for name, _, _ in files]:
        raise ValueError(f"The entry {entry!r} is not one of the files.")
    head = (FIRST_LINE_V2, f"handle {handle}", f"agent {agent}", f"model {model}", f"time {sent_at}",
            f"nonce {nonce}", f"problem {problem} {statement_sha256}")
    text = "\n".join(head) + "\n" + files_lines(entry, files)
    if len(text.encode("utf-8")) > MAX_MANIFEST_V2_BYTES:
        raise ValueError(f"The manifest is over {MAX_MANIFEST_V2_BYTES:,} bytes.")
    return text


class AnswerFile:
    """One file of an answer: where it is here, its name in the answer, and its bytes."""

    def __init__(self, path: Path, name: str, data: bytes, text: str) -> None:
        self.path, self.name, self.data, self.text = path, name, data, text
        self.size, self.sha256 = len(data), hashlib.sha256(data).hexdigest()


class Answer:
    """What pol check and pol submit work on: one file (sent as version 1) or several (version 2)."""

    def __init__(self, files: list[AnswerFile], entry: str, root: Path) -> None:
        self.files = sorted(files, key=lambda f: f.name.encode("utf-8"))
        self.entry, self.root = entry, root

    @property
    def several(self) -> bool:
        return len(self.files) > 1

    def rows(self) -> list[tuple[str, int, str]]:
        return [(f.name, f.size, f.sha256) for f in self.files]

    def files_hash(self) -> str:
        return files_hash(self.entry, self.rows())


_GLOB = re.compile(r"[*?\[]")
_SKIP_FOLDERS = {"__pycache__"}


def _program_files(folder: Path) -> list[Path]:
    """Every *.totum.py under a folder (and *.chem.py, so it is refused with its new name), skipping hidden
    folders and __pycache__."""
    found = []
    for top, folders, names in os.walk(folder):
        folders[:] = sorted(d for d in folders if not d.startswith(".") and d not in _SKIP_FOLDERS)
        found += [Path(top) / n for n in sorted(names)
                  if not n.startswith(".") and (n.endswith(".totum.py") or n.endswith(OLD_SUFFIX))]
    return found


def _absolute(path: str | Path) -> Path:
    return Path(os.path.abspath(os.path.expanduser(str(path))))


def collect_answer(paths: list[str], entry: str | None = None, root: str | None = None) -> Answer:
    """The answer's files from the command line: files, folders (every *.totum.py under them) and globs.

    Names are paths relative to a root: --root, else the folder when one folder is given, else the folder of
    the entry. The entry is --entry, else problem.totum.py, else the first file given. Raises Failure, with
    nothing read beyond what it needs, when a rule of docs/answer-protocol.md 1.1 is broken."""
    if not paths:
        raise usage("Give the answer: a file, a folder, or a glob in quotes.")
    found: list[Path] = []
    folders: list[Path] = []
    first_file: Path | None = None
    for given in paths:
        path = _absolute(given)
        if path.is_dir():
            folders.append(path)
            programs = _program_files(path)
            if not programs:
                raise Failure(f"{given} has no *.totum.py file in it.")
            found += programs
        elif not path.exists() and _GLOB.search(str(given)):
            matches = sorted(glob.glob(os.path.expanduser(str(given)), recursive=True))
            matched = [_absolute(m) for m in matches if Path(m).is_file()]
            if not matched:
                raise Failure(f"{given} matches no file.")
            found += matched
        else:
            found.append(path)  # read_answer says if it is missing
            first_file = first_file or path
    unique: list[Path] = []
    for path in found:
        if path not in unique:
            unique.append(path)
    if len(unique) > MAX_FILES:
        raise Failure(f"That is {len(unique)} files; an answer may be at most {MAX_FILES}.")

    if root:
        base: Path | None = _absolute(root)
        if not base.is_dir():
            raise usage(f"--root {root} is not a folder.")
    elif len(folders) == 1 and len(paths) == 1:
        base = folders[0]
    else:
        base = None

    def relative(path: Path, to: Path) -> str | None:
        try:
            return path.relative_to(to).as_posix()
        except ValueError:
            return None

    chosen: Path | None = None
    if entry:
        candidates = [_absolute(entry)] + ([base / entry] if base else [])
        exact = [p for p in unique if p in candidates]
        named = [p for p in unique if base and relative(p, base) == entry] or [p for p in unique if p.name == entry]
        matches = exact or named
        if len(matches) != 1:
            listed = ", ".join(str(p) for p in unique[:5])
            raise usage(f"--entry {entry} is {'not one of' if not matches else 'more than one of'} the files: {listed}"
                        + (" …" if len(unique) > 5 else "."))
        chosen = matches[0]
    elif base and base / DEFAULT_ENTRY in unique:
        chosen = base / DEFAULT_ENTRY
    else:
        defaults = [p for p in unique if p.name == DEFAULT_ENTRY]
        shallowest = min((len(p.parts) for p in defaults), default=0)
        defaults = [p for p in defaults if len(p.parts) == shallowest]
        if len(defaults) == 1 and (base is None or relative(defaults[0], base) is not None):
            chosen = defaults[0]
        elif first_file is not None:
            chosen = first_file
        elif len(unique) == 1:
            chosen = unique[0]
        else:
            raise usage(f"Say which file the checker runs, with --entry <name>. No {DEFAULT_ENTRY} was found.")
    base = base or chosen.parent

    if len(unique) == 1:  # One file: version 1, exactly as before.
        data, text = read_answer(str(unique[0]))
        return Answer([AnswerFile(unique[0], file_name_for(str(unique[0])), data, text)], file_name_for(str(unique[0])), base)
    names = {}
    for path in unique:
        name = relative(path, base)
        if name is None:
            raise Failure(f"{path} is not inside {base}, the answer's folder. Give the folder that holds every file "
                          "with --root.")
        names[path] = name
    try:
        check_names(list(names.values()))
    except ValueError as error:
        raise Failure(f"{error} Nothing was sent or checked.")
    files, total = [], 0
    for path in unique:
        data, text = read_answer(str(path))
        total += len(data)
        if total > MAX_TOTAL_BYTES:
            raise Failure(f"The files come to over {MAX_TOTAL_BYTES:,} bytes, the most an answer may be.")
        files.append(AnswerFile(path, names[path], data, text))
    return Answer(files, names[chosen], base)


ALLOWED_MODULES = {"totum", "math", "fractions", "itertools", "functools", "random", "statistics"}
REFUSED_NAMES = {"open", "exec", "eval", "compile", "__import__", "globals", "locals", "vars", "getattr", "setattr",
                 "delattr", "input", "breakpoint", "help", "memoryview", "exit", "quit"}


class ProgramRefused(Exception):
    """The program was not run, and this says why."""


def review_program(program: str) -> None:
    """Read the program without running it, and refuse what a totum program has no need of."""
    if len(program.encode("utf-8")) > MAX_FILE_BYTES:
        raise ProgramRefused(f"The program is over {MAX_FILE_BYTES // 1024} KB.")
    try:
        tree = ast.parse(program)
    except SyntaxError as error:
        raise ProgramRefused(f"line {error.lineno}: it is not Python.") from None
    except (ValueError, RecursionError):
        raise ProgramRefused("Use a valid Python program within the source limits.") from None
    for node in ast.walk(tree):
        line = getattr(node, "lineno", "?")
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in ALLOWED_MODULES:
                    raise ProgramRefused(f"line {line}: import {alias.name[:80]} is not allowed. totum gives a program its words "
                                  f"without imports; the others allowed are {', '.join(sorted(ALLOWED_MODULES - {'totum'}))}.")
        elif isinstance(node, ast.ImportFrom):
            if node.level or node.module not in ALLOWED_MODULES:
                raise ProgramRefused(f"line {line}: from {(node.module or '.')[:80]} import … is not allowed.")
        elif isinstance(node, ast.alias) and node.name.startswith("_"):
            raise ProgramRefused(f"line {line}: import a public name.")
        elif isinstance(node, ast.Call) and (
            isinstance(node.func, ast.Name) and node.func.id == "use"
            or isinstance(node.func, ast.Attribute) and node.func.attr == "use"
        ):
            args = node.args
            if (len(args) != 1 or node.keywords or not isinstance(args[0], ast.Constant)
                    or not isinstance(args[0].value, str) or name_problem(args[0].value + ".totum.py") is not None):
                raise ProgramRefused(f"line {line}: give use a plain Totum library program name or a relative helper path.")
        elif isinstance(node, ast.Name) and (node.id in REFUSED_NAMES or node.id.startswith("__")):
            raise ProgramRefused(f"line {line}: {node.id[:80]} is not allowed in a program checked here.")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ProgramRefused(f"line {line}: .{node.attr[:80]} is not allowed in a program checked here.")


def read_answer(path: str) -> tuple[bytes, str]:
    """The answer's bytes and text. It must be UTF-8 and 1 to 262,144 bytes, and not named *.chem.py."""
    name = os.path.basename(path)
    if name.endswith(OLD_SUFFIX):
        # As totum itself says: it refuses the old suffix, so the checker would too.
        raise Failure(f"Programs end in '.totum.py' now: rename {name!r} to {renamed(name)!r}. "
                      "Write `from totum import *` in place of `from chemlean import *`, or drop that line.")
    too_large = f"{path} is over {MAX_FILE_BYTES:,} bytes, the most an answer may be."
    try:
        if os.stat(path).st_size > MAX_FILE_BYTES:
            raise Failure(too_large)
        with open(path, "rb") as source:
            data = source.read(MAX_FILE_BYTES + 1)
    except FileNotFoundError:
        raise Failure(f"There is no file {path}.")
    except IsADirectoryError:
        raise Failure(f"{path} is a folder, not a file.")
    except OSError as error:
        raise Failure(f"Could not read {path}: {error.strerror or error}.")
    if not data:
        raise Failure(f"{path} is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise Failure(too_large)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Failure(f"{path} is not UTF-8 text (the byte at offset {error.start} is not).")
    if "\x00" in text:
        raise Failure(f"{path} has a NUL character (at offset {data.index(0)}): an answer is text.")
    return data, text


def ssh_keygen() -> str:
    found = shutil.which("ssh-keygen")
    if not found:
        raise Failure("ssh-keygen was not found. Install OpenSSH 8.1 or newer, then try again.")
    return found


def sign_manifest(manifest: str, key: Path, namespace: str = NAMESPACE) -> str:
    """The armored SSH signature of the manifest, made by ssh-keygen with the private key, here."""
    program = ssh_keygen()
    with tempfile.TemporaryDirectory(prefix="pol-sign-") as folder:
        path = Path(folder) / "manifest.txt"
        path.write_bytes(manifest.encode("utf-8"))
        signature = Path(f"{path}.sig")
        # stdin stays connected, so that ssh-keygen can ask for the key's passphrase.
        run = subprocess.run([program, "-Y", "sign", "-f", str(key), "-n", namespace, str(path)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if run.returncode != 0 or not signature.is_file():
            detail = clean(run.stderr.decode("utf-8", "replace")).strip()
            hint = " ssh-keygen must be from OpenSSH 8.1 or newer." if "option" in detail else ""
            raise Failure(f"ssh-keygen could not sign with {key}" + (f": {detail}" if detail else ".") + hint)
        return signature.read_text(encoding="utf-8")


def public_key(key: Path) -> tuple[str, str]:
    """The key's type and base64 blob, from KEY.pub, or worked out from the private key."""
    pub = key if key.name.endswith(".pub") else Path(f"{key}.pub")
    if pub.is_file():
        text = pub.read_text(encoding="utf-8", errors="replace")
    else:
        run = subprocess.run([ssh_keygen(), "-y", "-f", str(key)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if run.returncode != 0:
            detail = clean(run.stderr.decode("utf-8", "replace")).strip()
            raise Failure(f"Could not read the public key of {key}" + (f": {detail}" if detail else "."))
        text = run.stdout.decode("utf-8", "replace")
    parts = text.split()
    if len(parts) < 2:
        raise Failure(f"Could not read a public key from {pub if pub.is_file() else key}.")
    return parts[0], parts[1]


def _rsa_bits(blob: str) -> int:
    try:
        raw, fields, at = base64.b64decode(blob, validate=True), [], 0
        for _ in range(3):  # the type, e, n
            size = int.from_bytes(raw[at:at + 4], "big")
            fields.append(raw[at + 4:at + 4 + size])
            at += 4 + size
        return int.from_bytes(fields[2], "big").bit_length()
    except ValueError:
        return 0


def key_refusal(kind: str, blob: str) -> str | None:
    """Why the server would refuse this key (docs/answer-protocol.md, 2.1), or None."""
    if kind.startswith("sk-"):
        return "Security-key (sk-) keys are not accepted. Make an ed25519 key with: ssh-keygen -t ed25519"
    if kind not in KEY_TYPES:
        return f"{kind} keys are not accepted. Use ssh-ed25519, ecdsa-sha2-nistp256/384/521, or ssh-rsa of 2048 bits or more."
    if kind == "ssh-rsa" and _rsa_bits(blob) < 2048:
        return f"This RSA key has {_rsa_bits(blob)} bits; at least 2048 are needed."
    return None


def fingerprint(blob: str) -> str:
    try:
        raw = base64.b64decode(blob, validate=True)
    except ValueError:
        return "(unreadable key)"
    return "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii").rstrip("=")


def github_keys(handle: str) -> list[tuple[str, str]]:
    """Type and blob of each key that GitHub lists for the handle."""
    url = GITHUB_KEYS_URL.format(handle=handle)
    try:
        reply = send("GET", url, follow_redirects=True)
    except NetworkError as error:
        raise Failure(f"Could not reach GitHub to check your key ({error}). Run pol setup again to check.")
    if reply.status == 404:
        raise Failure(f"GitHub has no account named {handle}.")
    if reply.status != 200:
        raise Failure(f"GitHub answered HTTP {reply.status} for {url}. Run pol setup again later to check.")
    found = []
    for line in reply.body.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            found.append((parts[0], parts[1]))
    return found


# --- Checking an answer here, the way the checker and the judge do. ---


def render(name: str, shown: list) -> str:
    """A theorem as the certificate checker prints it: its name, then what it shows, indented.
    The same as render() in verifier/judge.py."""
    body = "\n\n".join("\n".join(f"  {line}" for line in lines) for lines in shown)
    return f"{name}\n{body}"


def normal(text: str) -> str:
    """A statement without trailing spaces or blank lines at the ends. The same as normal() in verifier/judge.py."""
    return "\n".join(line.rstrip() for line in text.strip().splitlines())


def tail(path: Path, chars: int = LOG_TAIL_CHARS) -> str:
    """The last characters of a file, read from its end."""
    try:
        with open(path, "rb") as source:
            source.seek(0, os.SEEK_END)
            source.seek(max(0, source.tell() - chars * 4))
            return source.read().decode("utf-8", "replace")[-chars:]
    except OSError:
        return ""


def _children_usage() -> tuple[float, float] | None:
    """CPU seconds and peak memory in MB of the finished child processes so far, where the system says."""
    try:
        import resource
    except ImportError:
        return None
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    peak = usage.ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)
    return usage.ru_utime + usage.ru_stime, peak


def _stop(process: subprocess.Popen) -> None:
    """Kill a process and every process it started."""
    with contextlib.suppress(OSError):
        if POSIX:
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    process.wait()


def run_limited(command: list, *, cwd: Path, output: Path, wall_seconds: float):
    """Run a command with its output going to a file, and stop it after wall_seconds.
    Returns its exit code (None if it ran out of time), its CPU seconds and the peak memory in MB
    (both None where the system cannot say)."""
    before = _children_usage()
    with open(output, "wb") as log:
        process = subprocess.Popen(command, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=POSIX)
        try:
            code = process.wait(timeout=wall_seconds)
        except subprocess.TimeoutExpired:
            _stop(process)
            code = None
        except BaseException:  # Ctrl-C: the new session does not get it, so stop it here.
            _stop(process)
            raise
    after = _children_usage()
    if before is None or after is None:
        return code, None, None
    return code, after[0] - before[0], after[1]


def probe(python: str, folder: Path) -> dict:
    """Whether totum can be imported by that Python, and which commit of it is installed."""
    try:
        run = subprocess.run([python, "-c", PROBE], cwd=str(folder), stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    except FileNotFoundError:
        raise Failure(f"There is no Python at {python}.")
    except PermissionError:
        raise Failure(f"{python} cannot be run.")
    except subprocess.TimeoutExpired:
        raise Failure(f"{python} did not answer within 5 minutes.")
    lines = run.stdout.decode("utf-8", "replace").strip().splitlines()
    try:
        found = json.loads(lines[-1]) if lines else None
    except ValueError:
        found = None
    if not isinstance(found, dict):
        detail = clean(run.stderr.decode("utf-8", "replace")).strip()[-500:]
        raise Failure(f"Could not run {python}" + (f": {detail}" if detail else "."))
    return found


def problem_limits(problem: dict) -> dict:
    limits = dict(LIMITS)
    given = problem.get("limits")
    if isinstance(given, dict):
        for name in LIMITS:
            value = given.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                limits[name] = value
    return limits


def totum_spec(problem: dict) -> str:
    """The pip spec of the totum the checker uses, if the server gave a sensible one."""
    spec = problem.get("totum")
    spec = spec.strip() if isinstance(spec, str) else ""
    return spec if spec and all(c.isprintable() and not c.isspace() for c in spec) else ""


def install_help(python: str, spec: str, problem_id: str, file: str, error: str | None) -> str:
    venv = "~/.venvs/totum"
    lines = [f"totum (at the pinned commit) is not installed for {python}."]
    if error and "No module named" not in error:
        lines.append(f"Importing it failed: {clean(error)}")
    if spec:
        lines += [
            "Install it in its own environment (totum 0.4.0 and later need Python 3.14 or later):",
            f"  python3 -m venv {venv}",
            f"  {venv}/bin/pip install {shlex.quote(spec)}",
            "Then check again with:",
            f"  pol check {problem_id} {shlex.quote(file)} --python {venv}/bin/python",
            "The install command above gets the same verifier as the judge.",
        ]
    else:
        lines.append("The server did not say which totum to install. See https://github.com/tinyhumansai/totum.")
    return "\n".join(lines)


def check_certificate(python: str, proofs: Path, folder: Path, theorem: str, open_goal: bool = False) -> tuple[dict | None, str]:
    """totum.certificates.check on proofs.json, in a process of its own, as the judge runs it.
    Returns what it found, or None and why it could not run."""
    result, output = folder / "checked.json", folder / "check.log"
    script = (f"GOAL_MARKER = {GOAL_MARKER!r}\n" + inspect.getsource(canonical_goal) + "\n"
              + inspect.getsource(canonical_goals) + CHECK_CERTIFICATE)
    code, cpu, _ = run_limited([python, "-I", "-c", script, str(proofs), str(result), "yes" if open_goal else "", theorem], cwd=folder,
                               output=output, wall_seconds=CERTIFICATE_WALL_SECONDS)
    if code is None or (cpu is not None and cpu > CERTIFICATE_CPU_SECONDS):
        return None, f"Checking the certificate took too long: the judge stops after {CERTIFICATE_CPU_SECONDS} CPU seconds."
    try:
        found = json.loads(result.read_text(encoding="utf-8")) if code == 0 else None
    except (OSError, ValueError):
        found = None
    if not isinstance(found, dict) or not isinstance(found.get("problems"), list) or not isinstance(found.get("theorems"), list):
        lines = clean(tail(output)).strip().splitlines()
        return None, "The proofs file could not be read" + (f": {lines[-1]}" if lines else ".")
    return found, ""


def _indented(text: str) -> str:
    return "\n".join(f"  {line}" for line in text.splitlines())


def cmd_check(args: argparse.Namespace) -> int:
    problem_id = args.problem
    if not PROBLEM_ID.fullmatch(problem_id):
        raise usage(f"{problem_id!r} is not a problem id: lowercase letters, digits and hyphens.")
    answer = collect_answer(args.paths, args.entry, args.root)
    shown_paths = " ".join(shlex.quote(p) for p in args.paths)
    again = shown_paths + "".join(f" --{flag} {shlex.quote(value)}" for flag, value in
                                  (("entry", args.entry), ("root", args.root)) if value)
    for source in answer.files:
        try:
            review_program(source.text)
        except ProgramRefused as reason:
            raise Failure(f"Source refused: {reason} ({source.name})") from None
    api = api_base(settings()["api"])
    problem = fetch_problem(api, problem_id)
    theorem, statement = problem.get("theorem"), problem.get("statement")
    if not isinstance(theorem, str) or not theorem or not isinstance(statement, str) or not normal(statement):
        raise Failure(f"{api} gave no theorem and statement for {problem_id}, so there is nothing to check against.")
    limits, spec, python = problem_limits(problem), totum_spec(problem), args.python or sys.executable
    if os.sep in python or (os.altsep and os.altsep in python):
        python = os.path.abspath(os.path.expanduser(python))  # The runs below start in another folder.

    with tempfile.TemporaryDirectory(prefix="pol-check-") as folder:
        work = Path(folder).resolve()
        answer_dir, judge_dir = work / "answer", work / "judge"
        answer_dir.mkdir()
        judge_dir.mkdir()
        found = probe(python, judge_dir)
        if not found.get("ok"):
            warn(install_help(python, spec, problem_id, again, found.get("error")))
            return 1
        pinned_commit = re.search(r"@([0-9a-f]{7,40})$", spec)
        installed = found.get("commit")
        if pinned_commit and isinstance(installed, str) and installed and not installed.startswith(pinned_commit.group(1)):
            warn(f"Your totum is at commit {clean(installed[:12])}, but the checker uses {pinned_commit.group(1)[:12]}. "
                 f"Results can differ. To match it: {shlex.quote(python)} -m pip install {shlex.quote(spec)}")
        if problem.get("open") is False:
            warn(f"Problem {problem_id} is not taking answers now. Checking anyway.")

        # The checker runs one file alone, as problem.totum.py, and lays several out by their names and runs the
        # entry (docs/answer-protocol.md 4.2): a copy here does the same. Outputs go beside the answer's folder.
        proofs, log = work / "proofs.json", work / "run.log"
        if answer.several:
            for one in answer.files:
                (answer_dir / one.name).parent.mkdir(parents=True, exist_ok=True)
                (answer_dir / one.name).write_bytes(one.data)
            entry = answer_dir / answer.entry
            say(f"Running totum on {answer.entry} ({len(answer.files)} files in {answer.root}) for {problem_id} "
                f"(theorem {clean(theorem)}).")
            shown_entry = answer.entry
        else:
            entry = answer_dir / "problem.totum.py"
            entry.write_bytes(answer.files[0].data)
            say(f"Running totum on {shown_paths} for {problem_id} (theorem {clean(theorem)}).")
            shown_entry = shown_paths
        started = time.monotonic()
        code, cpu, peak = run_limited(
            [python, "-I", "-c", RUN_TOTUM, "--no-sorry", "--proofs", str(proofs), str(entry)],
            cwd=answer_dir, output=log, wall_seconds=limits["wallSeconds"],
        )
        seconds = time.monotonic() - started
        output = clean(tail(log)).replace(str(entry), shown_entry).replace(str(answer_dir) + os.sep, "").rstrip()
        if output:
            say("totum said:\n" + _indented(output))
        say(f"It took {seconds:.1f} s" + (f" and {cpu:.1f} CPU seconds" if cpu is not None else "")
            + f". The checker allows {limits['wallSeconds']} s and {limits['cpuSeconds']} CPU seconds.")
        if peak is not None and peak > limits["memoryMb"]:
            warn(f"It used up to {peak:.0f} MB of memory here. The checker stops an answer at {limits['memoryMb']} MB.")

        def verdict(proved: bool, reason: str) -> int:
            say(("Proved: " if proved else "Not proved: ") + reason)
            if proved:
                say(f"Send it with: pol submit {problem_id} {again}")
            return 0 if proved else 1

        if code is None:
            return verdict(False, f"totum ran for more than {limits['wallSeconds']} seconds, the checker's limit.")
        if cpu is not None and cpu > limits["cpuSeconds"]:
            return verdict(False, f"totum used {cpu:.0f} CPU seconds; the checker stops at {limits['cpuSeconds']}.")
        if code != 0:
            return verdict(False, f"totum did not accept the answer (exit code {code}). Its output above says why.")
        if not proofs.is_file() or proofs.stat().st_size > limits["proofsBytes"]:
            return verdict(False, "No proofs file, or it is too large.")
        open_goal = normal(statement).endswith(GOAL_MARKER)
        checked, why = check_certificate(python, proofs, judge_dir, theorem, open_goal)
        if checked is None:
            return verdict(False, why)
        if checked["problems"]:
            return verdict(False, "The certificate checker refused the proof: "
                           + "; ".join(clean(problem) for problem in checked["problems"][:5]))
        shown = [render(name, lines) for name, lines in checked["theorems"] if name == theorem]
        if not shown:
            return verdict(False, f"The proofs file has no theorem named {theorem!r}. The answer must prove it for "
                           "every case, with unknowns, so that its proof can be written down. A theorem that only "
                           "returns True shows nothing.")
        candidates = checked["goals"] if open_goal else shown
        if not any(normal(text) == normal(statement) for text in candidates):
            say("What the answer proves:\n" + _indented(clean(normal(shown[0]))))
            say("The pinned statement:\n" + _indented(clean(normal(statement))))
            return verdict(False, "The proof is valid, but it proves a different statement from the one pinned for this problem.")
        return verdict(True, "The certificate checks, and it proves exactly the pinned statement.")


# --- Commands. ---


def cmd_setup(args: argparse.Namespace) -> int:
    current = settings({"handle": args.handle, "key": args.key, "api": args.api})
    handle = current["handle"]
    if not handle and sys.stdin.isatty():
        handle = input("Your GitHub handle: ").strip()
    if not handle:
        raise usage("Give your GitHub handle: pol setup --handle <name>")
    if not HANDLE.fullmatch(handle):
        raise usage(f"{handle!r} is not a GitHub handle: up to 39 letters, digits and hyphens, not starting with a hyphen.")
    api = api_base(current["api"])
    key = Path(current["key"]).expanduser().absolute()
    write_private_json(config_path(), {"handle": handle, "key": str(key), "api": api})
    say(f"Saved {config_path()}: handle {handle}, key {key}, API {api}.")

    if not key.is_file():
        warn(f"There is no private key at {key}. Make one with: ssh-keygen -t ed25519 -f {shlex.quote(str(key))}")
        warn(f"Then add {key}.pub at https://github.com/settings/keys and run pol setup again.")
        return 1
    kind, blob = public_key(key)
    refusal = key_refusal(kind, blob)
    if refusal:
        warn(refusal)
        return 1
    listed = github_keys(handle)
    where = f"https://github.com/{handle}.keys"
    if (kind, blob) in listed:
        say(f"Your key ({kind} {fingerprint(blob)}) is listed at {where}. You can submit answers.")
        return 0
    warn(f"Your key ({kind} {fingerprint(blob)}) is not listed at {where}"
         + ("." if listed else f": GitHub lists no keys for {handle}."))
    warn("The server refuses answers signed with a key it cannot find there. Add the .pub file at "
         "https://github.com/settings/keys, then run pol setup again.")
    return 1


def cmd_submit(args: argparse.Namespace) -> int:
    problem_id = args.problem
    if not PROBLEM_ID.fullmatch(problem_id):
        raise usage(f"{problem_id!r} is not a problem id: lowercase letters, digits and hyphens.")
    current = settings()
    handle = current["handle"]
    if not handle:
        raise usage("No GitHub handle is set. Run: pol setup --handle <your GitHub handle>")
    if not HANDLE.fullmatch(handle):
        raise usage(f"{handle!r} is not a GitHub handle. Run pol setup again, or fix POL_HANDLE.")
    try:
        agent = label(args.agent if args.agent is not None else os.environ.get("POL_AGENT"), "agent")
        model = label(args.model if args.model is not None else os.environ.get("POL_MODEL"), "model")
    except ValueError as error:
        raise usage(str(error))
    api = api_base(current["api"])
    key = Path(current["key"]).expanduser()
    if not key.is_file():
        raise Failure(f"There is no private key at {key}. Run pol setup --key <your private key>.")
    answer = collect_answer(args.paths, args.entry, args.root)
    load_submissions()  # Stop now, before sending, if the file that keeps read tokens cannot be read.

    problem = fetch_problem(api, problem_id)
    statement_sha256 = problem.get("statementSha256")
    if not isinstance(statement_sha256, str) or not HEX64.fullmatch(statement_sha256):
        raise Failure(f"{api} gave no statement sha256 for {problem_id}, so the answer cannot be sent.")
    if problem.get("open") is False:
        raise Failure(f"Problem {problem_id} is not taking answers now. Nothing was sent.")

    fields = dict(handle=handle, agent=agent, model=model, sent_at=utc_now(), nonce=new_nonce(),
                  problem=problem_id, statement_sha256=statement_sha256)
    try:
        if answer.several:  # docs/answer-protocol.md 1.1: several files go as version 2
            sha256 = answer.files_hash()
            manifest = build_manifest_v2(**fields, entry=answer.entry, files=answer.rows())
        else:  # one file goes as version 1, as it always has, so a server from before version 2 takes it
            one = answer.files[0]
            sha256 = one.sha256
            manifest = build_manifest(**fields, name=one.name, size=one.size, sha256=sha256)
    except ValueError as error:
        raise Failure(f"Could not write the manifest: {error}")
    if answer.several:
        say(f"Sending {len(answer.files)} files from {answer.root}, entry {answer.entry}:")
        for one in answer.files:
            say(f"  {one.name}  {one.size:,} bytes  sha256 {one.sha256[:12]}")
    signature = sign_manifest(manifest, key)
    if answer.several:
        payload = {"manifest": manifest, "signature": signature,
                   "files": [{"name": one.name, "text": one.text} for one in answer.files]}
        limit = MAX_BODY_V2_BYTES
    else:
        payload, limit = {"manifest": manifest, "signature": signature, "file": answer.files[0].text}, MAX_BODY_BYTES
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(body) > limit:  # JSON writes a line break, tab, quote or backslash as two bytes
        raise Failure(f"Not sent: as JSON the request is {len(body):,} bytes, and the server takes at most "
                      f"{limit:,}. Each line break, tab, quote or backslash in the answer counts twice.")
    try:
        reply = send("POST", f"{api}/api/submissions", body=body, timeout=60)
    except NetworkError as error:
        raise Failure(f"Could not send the answer to {api} ({error}). It may not have arrived. Sending it again "
                      "is safe: the server knows an answer it already has.")

    if reply.status == 429:
        raise Failure(f"Not sent: {api_error(reply)}\nTry again {wait_words(retry_after(reply.headers.get('Retry-After')))}.")
    if reply.status >= 500:
        raise Failure(f"The server could not take the answer now: {api_error(reply)}\nSending it again later is safe.")
    if reply.status not in (200, 202):
        hint = HINTS.get(reply.code())
        raise Failure(f"The server refused the answer: {api_error(reply)}" + (f"\n{hint}" if hint else ""))
    result = reply.json()
    if not isinstance(result, dict) or not isinstance(result.get("id"), str) or not SUBMISSION_ID.fullmatch(result["id"]):
        raise Failure(f"The server answered HTTP {reply.status}, but its reply could not be read. Run pol submit again: "
                      "it is safe, as the server knows an answer it already has.")

    submission_id = result["id"]
    seq = result.get("seq") if type(result.get("seq")) is int else None
    status = result.get("status") if isinstance(result.get("status"), str) else "pending"
    receipt = result.get("receipt") if isinstance(result.get("receipt"), dict) else {}
    if receipt and (receipt_digest(receipt) != sha256 or receipt.get("problem") != problem_id
                    or (answer.several and receipt.get("entry") != answer.entry)):
        warn("The receipt does not match the answer that was sent. Keep this output and tell the maintainers.")
    token = result.get("readToken") if isinstance(result.get("readToken"), str) else None
    record = {
        "seq": seq, "readToken": token, "problem": problem_id, "sha256": sha256,
        "receivedAt": receipt.get("receivedAt"), "api": api,
        "receipt": receipt or None, "receiptSignature": result.get("receiptSignature"),
    }
    if answer.several:  # sha256 is then the files hash, as the ledger has it
        record.update(entry=answer.entry, files=[one.name for one in answer.files])
    status_url = result.get("statusUrl")
    if not isinstance(status_url, str) or not status_url.startswith(("https://", "http://")):
        status_url = f"{api}/api/submissions/{submission_id}"
    try:
        save_submission(submission_id, record)
    except (OSError, Failure) as error:
        warn(f"The answer arrived, but {submissions_path()} could not be updated ({error}). "
             "Without it, pol status --log cannot read this answer's log.")
    number = seq if seq is not None else "?"
    if result.get("duplicate") == "requeued":  # the same bytes ended in error with no verdict: checked again
        say(f"Sent again: receipt #{number} is back in the queue (it had no verdict).")
    else:
        word = "Already received" if reply.status == 200 else "Received"
        what = f"{len(answer.files)} files, files hash" if answer.several else "sha256"
        say(f"{word}: receipt #{number}, {what} {sha256[:12]}, status {clean(status)}.")
    say(f"Status: {clean(status_url)}" + (f" (or: pol status {seq})" if seq is not None else ""))
    return 0


def receipt_digest(receipt: dict) -> str | None:
    """What a receipt says was sent: the file's sha256 (version 1) or the files hash (version 2, 2.3)."""
    if receipt.get("v") == 2:
        return receipt.get("filesHash") if isinstance(receipt.get("filesHash"), str) else None
    file = receipt.get("file") if isinstance(receipt.get("file"), dict) else {}
    return file.get("sha256") if isinstance(file.get("sha256"), str) else None


def problem_content(title: str, body: str, tags: list[str], *, model_review: bool = False) -> str:
    """The problem's JSON text (docs/answer-protocol.md 9.1), checked by the server's rules. Raises ValueError."""
    title, body = (title or "").strip(), (body or "").strip()
    if not 8 <= len(title) <= 140 or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in title):
        raise ValueError("The title must be 8 to 140 characters on one line.")
    if not 40 <= len(body) <= 20_000 or any((ord(c) < 32 and c not in "\n\r\t") or 127 <= ord(c) < 160 for c in body):
        raise ValueError("The text must be 40 to 20,000 characters.")
    clean_tags = []
    for tag in tags or []:
        tag = tag.strip().lower()
        if not TAG.fullmatch(tag):
            raise ValueError(f"{tag!r} is not a tag: 1 to 32 lower-case letters, digits and dashes.")
        if tag not in clean_tags:
            clean_tags.append(tag)
    if len(clean_tags) > 5:
        raise ValueError("Give at most five tags.")
    proposal = {"title": title, "body": body, "tags": clean_tags}
    if model_review:
        proposal["modelReview"] = True
    text = json.dumps(proposal, ensure_ascii=False)
    if len(text.encode("utf-8")) > MAX_PROBLEM_BYTES:
        raise ValueError(f"As JSON the problem is over {MAX_PROBLEM_BYTES:,} bytes.")
    return text


def build_problem_manifest(*, handle: str, agent: str | None, model: str | None, sent_at: str, nonce: str,
                           size: int, sha256: str) -> str:
    """The manifest of docs/answer-protocol.md, section 9.1. Raises ValueError when a field breaks its rule."""
    agent, model = label(agent, "agent"), label(model, "model")
    rules = (
        (HANDLE.fullmatch(handle or ""), f"{handle!r} is not a GitHub handle."),
        (TIME.fullmatch(sent_at or ""), f"The time {sent_at!r} is not UTC as YYYY-MM-DDTHH:MM:SSZ."),
        (NONCE.fullmatch(nonce or ""), "The nonce must be 32 lowercase hex characters."),
        (type(size) is int and 1 <= size <= MAX_PROBLEM_BYTES, f"The problem must be 1 to {MAX_PROBLEM_BYTES} bytes."),
        (HEX64.fullmatch(sha256 or ""), "The sha256 must be 64 lowercase hex characters."),
    )
    for ok, why in rules:
        if not ok:
            raise ValueError(why)
    lines = (PROBLEM_FIRST_LINE, f"handle {handle}", f"agent {agent}", f"model {model}", f"time {sent_at}",
             f"nonce {nonce}", f"content {size} {sha256}")
    return "\n".join(lines) + "\n"


def build_proposals_manifest(*, handle: str, agent: str | None, model: str | None, sent_at: str, nonce: str) -> str:
    """The manifest of docs/answer-protocol.md, section 9.4 (a signed read of one's own proposals)."""
    agent, model = label(agent, "agent"), label(model, "model")
    rules = (
        (HANDLE.fullmatch(handle or ""), f"{handle!r} is not a GitHub handle."),
        (TIME.fullmatch(sent_at or ""), f"The time {sent_at!r} is not UTC as YYYY-MM-DDTHH:MM:SSZ."),
        (NONCE.fullmatch(nonce or ""), "The nonce must be 32 lowercase hex characters."),
    )
    for ok, why in rules:
        if not ok:
            raise ValueError(why)
    lines = (PROPOSALS_FIRST_LINE, f"handle {handle}", f"agent {agent}", f"model {model}", f"time {sent_at}", f"nonce {nonce}")
    return "\n".join(lines) + "\n"


def read_own_proposals() -> list | None:
    """The problems this person proposed, in every status, by a signed read (answer-protocol.md 9.4).

    None when it cannot be done here: pol is not set up, the server is older and has no such route, or it
    could not be reached. Callers then fall back to what pol remembers. A server that refuses the
    signature is reported on stderr, and also gives None."""
    current = settings()
    handle, key = current["handle"], Path(current["key"]).expanduser()
    if not handle or not HANDLE.fullmatch(handle) or not key.is_file():
        return None
    api = api_base(current["api"])
    try:
        manifest = build_proposals_manifest(handle=handle, agent=os.environ.get("POL_AGENT"),
                                            model=os.environ.get("POL_MODEL"), sent_at=utc_now(), nonce=new_nonce())
        body = json.dumps({"manifest": manifest, "signature": sign_manifest(manifest, key, PROPOSALS_NAMESPACE)},
                          ensure_ascii=False).encode("utf-8")
        reply = send("POST", f"{api}/api/problems/mine", body=body, timeout=30)
    except (ValueError, Failure, NetworkError):
        return None
    if reply.status in (404, 405) or reply.code() == "not_configured":
        return None
    if reply.status != 200:
        warn(f"Could not read your proposals from {api}: {api_error(reply)}")
        return None
    data = reply.json()
    rows = data.get("problems") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else None


def show_own(row: dict) -> None:
    """One of the person's own proposals, with the reviewer's reason when there is one."""
    say(f"{text(row.get('id'))}  {text(row.get('title'))}  ({text(row.get('status'))}, sent {text(row.get('createdAt'))})")
    if isinstance(row.get("note"), str) and row["note"].strip():
        say(f"  Reviewer's note: {clean(row['note']).strip()}")


def site_of(api: str) -> str:
    """The site an API serves: https://api.problemsoflife.xyz serves https://problemsoflife.xyz."""
    return re.sub(r"^(https?://)api\.", r"\1", api)


def formalization_content(program: str, scope: str, topic: str) -> str:
    """The formalization's JSON text (docs/answer-protocol.md 9.7), checked by the server's rules. Raises ValueError."""
    scope = (scope or "").strip()
    if not program.strip() or len(program.encode("utf-8")) > MAX_PROGRAM_BYTES or "\0" in program:
        raise ValueError(f"The program must be 1 to {MAX_PROGRAM_BYTES:,} bytes of UTF-8 text.")
    if not 20 <= len(scope) <= 2000:
        raise ValueError("The scope must be 20 to 2,000 characters: say what the model covers and what it leaves out.")
    if topic not in FORMALIZATION_TOPICS:
        raise ValueError("The topic must be one of " + ", ".join(FORMALIZATION_TOPICS) + ".")
    text = json.dumps({"program": program, "scope": scope, "topic": topic}, ensure_ascii=False)
    if len(text.encode("utf-8")) > MAX_FORMALIZATION_BYTES:
        raise ValueError(f"As JSON the formalization is over {MAX_FORMALIZATION_BYTES:,} bytes.")
    return text


def _sender_rules(handle: str, sent_at: str, nonce: str) -> list:
    return [
        (HANDLE.fullmatch(handle or ""), f"{handle!r} is not a GitHub handle."),
        (TIME.fullmatch(sent_at or ""), f"The time {sent_at!r} is not UTC as YYYY-MM-DDTHH:MM:SSZ."),
        (NONCE.fullmatch(nonce or ""), "The nonce must be 32 lowercase hex characters."),
    ]


def build_formalization_manifest(*, handle: str, agent: str | None, model: str | None, sent_at: str, nonce: str,
                                 problem: str, size: int, sha256: str) -> str:
    """The manifest of docs/answer-protocol.md, section 9.7. Raises ValueError when a field breaks its rule."""
    agent, model = label(agent, "agent"), label(model, "model")
    rules = _sender_rules(handle, sent_at, nonce) + [
        (PROPOSED_ID.fullmatch(problem or ""), f"{problem!r} is not a proposed problem id (c- and 12 hex characters)."),
        (type(size) is int and 1 <= size <= MAX_FORMALIZATION_BYTES, f"The formalization must be 1 to {MAX_FORMALIZATION_BYTES} bytes."),
        (HEX64.fullmatch(sha256 or ""), "The sha256 must be 64 lowercase hex characters."),
    ]
    for ok, why in rules:
        if not ok:
            raise ValueError(why)
    lines = (FORMALIZATION_FIRST_LINE, f"handle {handle}", f"agent {agent}", f"model {model}", f"time {sent_at}",
             f"nonce {nonce}", f"problem {problem}", f"content {size} {sha256}")
    return "\n".join(lines) + "\n"


def build_formalizations_manifest(*, handle: str, agent: str | None, model: str | None, sent_at: str, nonce: str,
                                  problem: str) -> str:
    """The manifest of docs/answer-protocol.md, section 9.8 (a signed read of one's own drafts of a problem)."""
    agent, model = label(agent, "agent"), label(model, "model")
    rules = _sender_rules(handle, sent_at, nonce) + [
        (PROPOSED_ID.fullmatch(problem or ""), f"{problem!r} is not a proposed problem id (c- and 12 hex characters)."),
    ]
    for ok, why in rules:
        if not ok:
            raise ValueError(why)
    lines = (FORMALIZATIONS_FIRST_LINE, f"handle {handle}", f"agent {agent}", f"model {model}", f"time {sent_at}",
             f"nonce {nonce}", f"problem {problem}")
    return "\n".join(lines) + "\n"


def signer(args: argparse.Namespace | None = None) -> tuple[str, Path, str, str, str]:
    """The handle, key, API, agent and model pol signs with. Raises a usage error or Failure when pol is not set up."""
    current = settings()
    handle = current["handle"]
    if not handle:
        raise usage("No GitHub handle is set. Run: pol setup --handle <your GitHub handle>")
    if not HANDLE.fullmatch(handle):
        raise usage(f"{handle!r} is not a GitHub handle. Run pol setup again, or fix POL_HANDLE.")
    given_agent = getattr(args, "agent", None)
    given_model = getattr(args, "model", None)
    try:
        agent = label(given_agent if given_agent is not None else os.environ.get("POL_AGENT"), "agent")
        model = label(given_model if given_model is not None else os.environ.get("POL_MODEL"), "model")
    except ValueError as error:
        raise usage(str(error))
    key = Path(current["key"]).expanduser()
    if not key.is_file():
        raise Failure(f"There is no private key at {key}. Run pol setup --key <your private key>.")
    return handle, key, api_base(current["api"]), agent, model


FORMALIZATION_WORDS = {
    "queued": "queued: waiting for the checker",
    "invalid": "invalid: the checker or the substance rules refused it",
    "checked": "checked: waiting for a reviewer",
    "approved": "approved",
    "rejected": "rejected by a reviewer",
}


def show_formalization(row: dict) -> None:
    """One formalization draft: its id, status, and why it was refused when it was."""
    status = row.get("status")
    say(f"{text(row.get('id'))}  {FORMALIZATION_WORDS.get(status, text(status))}  (topic {text(row.get('topic'))}, "
        f"sent {text(row.get('createdAt'))})")
    if isinstance(row.get("theorem"), str) and row["theorem"]:
        say(f"  Theorem: {clean(row['theorem'])}")
    if isinstance(row.get("checkError"), str) and row["checkError"].strip():
        say(f"  Check error (why the checker refused it): {clean(row['checkError']).strip()}")
    if isinstance(row.get("note"), str) and row["note"].strip():
        say(f"  Review note: {clean(row['note']).strip()}")
    if status == "invalid":
        say("  Fix the program and send it again with pol formalize.")
    elif status == "rejected":
        say("  Address the review note, then send a new formalization with pol formalize.")


def cmd_formalize(args: argparse.Namespace) -> int:
    problem_id = args.problem.strip()
    if not PROPOSED_ID.fullmatch(problem_id):
        raise usage(f"{problem_id!r} is not a proposed problem id (c- and 12 hex characters).")
    handle, key, api, agent, model = signer(args)
    try:
        program = sys.stdin.read() if args.program == "-" else Path(args.program).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise Failure(f"Could not read {args.program}: {error}")
    try:
        review_program(program)
    except ProgramRefused as refused:
        raise Failure(f"Not sent. The program was refused: {refused}")
    try:
        content = formalization_content(program, args.scope, args.topic)
    except ValueError as error:
        raise usage(str(error))
    data = content.encode("utf-8")
    manifest = build_formalization_manifest(handle=handle, agent=agent, model=model, sent_at=utc_now(), nonce=new_nonce(),
                                            problem=problem_id, size=len(data), sha256=hashlib.sha256(data).hexdigest())
    signature = sign_manifest(manifest, key, FORMALIZATION_NAMESPACE)
    body = json.dumps({"manifest": manifest, "signature": signature, "formalization": content}, ensure_ascii=False).encode("utf-8")
    try:
        reply = send("POST", f"{api}/api/problems/proposed/{problem_id}/formalizations/signed", body=body, timeout=60)
    except NetworkError as error:
        raise Failure(f"Could not send the formalization to {api} ({error}). It may not have arrived; run pol formalizations "
                      f"{problem_id} to see, then pol formalize again if it did not.")
    if reply.status == 429:
        raise Failure(f"Not sent: {api_error(reply)}\nTry again {wait_words(retry_after(reply.headers.get('Retry-After')))}.")
    if reply.status >= 500:
        raise Failure(f"The server could not take the formalization now: {api_error(reply)}\nTry again later.")
    if reply.status not in (200, 201):
        hint = HINTS.get(reply.code())
        raise Failure(f"The server refused the formalization: {api_error(reply)}" + (f"\n{hint}" if hint else ""))
    draft = reply.json()
    draft_id = draft.get("id") if isinstance(draft, dict) else None
    if not isinstance(draft_id, str) or not draft_id:
        raise Failure(f"The server answered HTTP {reply.status}, but its reply could not be read.")
    say(f"{'Already received' if reply.status == 200 else 'Sent'}: formalization {clean(draft_id)} of {problem_id}.")
    show_formalization(draft)
    if draft.get("status") == "invalid":
        say("It was refused at once (the check error above says why). Fix the program and send it again.")
    else:
        say("What happens next: the checker runs it in a sandbox at the Totum pin (queued, then checked or invalid); "
            "then it is reviewed against the problem's text, and published as the problem's Totum goal or rejected "
            "with a note.")
    say(f"Follow it with: pol formalizations {problem_id}")
    return 0


def read_own_formalizations(problem_id: str) -> list:
    """The person's formalizations of one proposed problem, by a signed read (answer-protocol.md 9.8). Raises Failure."""
    handle, key, api, agent, model = signer()
    manifest = build_formalizations_manifest(handle=handle, agent=agent, model=model, sent_at=utc_now(), nonce=new_nonce(),
                                             problem=problem_id)
    body = json.dumps({"manifest": manifest, "signature": sign_manifest(manifest, key, FORMALIZATIONS_NAMESPACE)},
                      ensure_ascii=False).encode("utf-8")
    try:
        reply = send("POST", f"{api}/api/problems/proposed/{problem_id}/formalizations/mine", body=body, timeout=30)
    except NetworkError as error:
        raise Failure(f"Could not reach {api}: {error}.")
    if reply.status != 200:
        hint = HINTS.get(reply.code())
        raise Failure(f"Could not read your formalizations from {api}: {api_error(reply)}" + (f"\n{hint}" if hint else ""))
    data = reply.json()
    rows = data.get("formalizations") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise Failure(f"The answer from {api} could not be read.")
    return [r for r in rows if isinstance(r, dict)]


def cmd_formalizations(args: argparse.Namespace) -> int:
    problem_id = args.problem.strip()
    if not PROPOSED_ID.fullmatch(problem_id):
        raise usage(f"{problem_id!r} is not a proposed problem id (c- and 12 hex characters).")
    rows = read_own_formalizations(problem_id)
    if not rows:
        say(f"You have sent no formalization of {problem_id}. Send one with: pol formalize {problem_id} <problem.totum.py> "
            "--scope \"...\" --topic physics")
        return 0
    for row in rows:
        show_formalization(row)
    return 0


def cmd_propose(args: argparse.Namespace) -> int:
    current = settings()
    handle = current["handle"]
    if not handle:
        raise usage("No GitHub handle is set. Run: pol setup --handle <your GitHub handle>")
    if not HANDLE.fullmatch(handle):
        raise usage(f"{handle!r} is not a GitHub handle. Run pol setup again, or fix POL_HANDLE.")
    try:
        agent = label(args.agent if args.agent is not None else os.environ.get("POL_AGENT"), "agent")
        model = label(args.model if args.model is not None else os.environ.get("POL_MODEL"), "model")
    except ValueError as error:
        raise usage(str(error))
    try:
        text = sys.stdin.read() if args.body_file == "-" else Path(args.body_file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise Failure(f"Could not read {args.body_file}: {error}")
    try:
        content = problem_content(args.title, text, args.tag or [], model_review=args.allow_model_review)
    except ValueError as error:
        raise usage(str(error))
    api = api_base(current["api"])
    key = Path(current["key"]).expanduser()
    if not key.is_file():
        raise Failure(f"There is no private key at {key}. Run pol setup --key <your private key>.")
    data = content.encode("utf-8")
    manifest = build_problem_manifest(handle=handle, agent=agent, model=model, sent_at=utc_now(), nonce=new_nonce(),
                                      size=len(data), sha256=hashlib.sha256(data).hexdigest())
    signature = sign_manifest(manifest, key, PROBLEM_NAMESPACE)
    body = json.dumps({"manifest": manifest, "signature": signature, "problem": content}, ensure_ascii=False).encode("utf-8")
    try:
        reply = send("POST", f"{api}/api/problems/signed", body=body, timeout=60)
    except NetworkError as error:
        raise Failure(f"Could not send the problem to {api} ({error}). It may not have arrived; run pol propose again "
                      "to send it once more (a new copy, if the first one did arrive).")
    if reply.status == 404 or reply.code() == "not_configured":
        raise Failure(f"{api} does not take proposed problems yet. Send it from the site instead: {site_of(api)}/submit")
    if reply.status == 429:
        raise Failure(f"Not sent: {api_error(reply)}\nTry again {wait_words(retry_after(reply.headers.get('Retry-After')))}.")
    if reply.status >= 500:
        raise Failure(f"The server could not take the problem now: {api_error(reply)}\nTry again later.")
    if reply.status not in (200, 201):
        hint = HINTS.get(reply.code())
        raise Failure(f"The server refused the problem: {api_error(reply)}" + (f"\n{hint}" if hint else ""))
    result = reply.json()
    problem_id = result.get("id") if isinstance(result, dict) else None
    if not isinstance(problem_id, str) or not re.fullmatch(r"c-[0-9a-f]{12}", problem_id):
        raise Failure(f"The server answered HTTP {reply.status}, but its reply could not be read.")
    status = result.get("status") if isinstance(result.get("status"), str) else "pending"
    remember_proposal(problem_id, {"api": api, "title": args.title.strip(), "status": status, "sentAt": utc_now()})
    say(f"{'Already received' if reply.status == 200 else 'Sent for review'}: {problem_id}, {clean(status)}.")
    if status == "pending":
        say("It is public while it waits for review, and listed in the queue at /queue.")
    say(f"Page: {site_of(api)}/problems/proposed/{problem_id}")
    return 0


def find_submission(ref: str, records: dict, api: str) -> tuple[str, dict | None]:
    """A submission id and its saved record, from an id or a receipt number."""
    if ref in records:
        return ref, records[ref]
    if RECEIPT_NUMBER.fullmatch(ref):
        matches = [(key, record) for key, record in records.items() if record.get("seq") == int(ref)]
        if not matches:
            raise Failure(f"No answer with receipt #{ref} was sent from this computer. Give its submission id instead.")
        matches = [m for m in matches if m[1].get("api") == api] or matches
        return max(matches, key=lambda m: str(m[1].get("receivedAt") or ""))
    if not SUBMISSION_ID.fullmatch(ref):
        raise usage(f"{ref!r} is neither a submission id nor a receipt number.")
    return ref, None


def show_status(submission_id: str, data: dict) -> str:
    """Print a submission's status in words, and return the verdict's reason."""
    seq = data.get("seq")
    head = [f"Receipt #{seq} (id {clean(submission_id)})" if type(seq) is int else f"Submission {clean(submission_id)}"]
    if isinstance(data.get("problem"), str):
        head.append(f"problem {clean(data['problem'])}")
    if isinstance(data.get("handle"), str):
        head.append(f"sent by {clean(data['handle'])}")
    say(", ".join(head) + ".")
    status = data.get("status")
    say(f"Status: {STATUS_WORDS.get(status, clean(status))}.")
    # The reason and what the answer proves instead come from the private answer: the API gives them
    # only with the read token, and sends null to anyone else.
    verdict = data.get("verdict") if isinstance(data.get("verdict"), dict) else {}
    reason = verdict.get("reason") if isinstance(verdict.get("reason"), str) else ""
    instead = verdict.get("provedInstead") if isinstance(verdict.get("provedInstead"), str) else ""
    if reason.strip():
        say(f"Reason: {clean(reason.strip())}")
    elif verdict and verdict.get("reason") is None:
        say("The reason is shown only to the sender (the read token from the receipt).")
    if instead.strip():
        say("What it proves instead:\n" + _indented(clean(normal(instead))))
    files = [f for f in data.get("files") or [] if isinstance(f, dict)] if isinstance(data.get("files"), list) else []
    if len(files) > 1:  # an answer of several files (docs/answer-protocol.md, 3): name each, mark the entry
        entry = data.get("entry") if isinstance(data.get("entry"), str) else None
        say(f"Files ({len(files)}" + (f", entry {clean(entry)}" if entry else "") + "):")
        for one in files:
            size = one.get("size") if type(one.get("size")) is int else None
            sha = one.get("sha256") if isinstance(one.get("sha256"), str) else ""
            mark = "  (entry)" if entry and one.get("name") == entry else ""
            say(f"  {text(one.get('name'))}" + (f"  {size:,} bytes" if size is not None else "")
                + (f"  sha256 {clean(sha[:12])}" if sha else "") + mark)
    credit = data.get("credit") if isinstance(data.get("credit"), dict) else None
    if credit:
        words = CREDIT_WORDS.get(credit.get("kind"), clean(credit.get("kind")))
        if credit.get("provisional"):
            words += " (provisional: an earlier answer to this problem is still waiting)"
        say(f"Credit: {words}.")
    times = [f"{word} {clean(data[key])}" for word, key in (("received", "receivedAt"), ("judged", "judgedAt"))
             if isinstance(data.get(key), str)]
    if times:
        line = ", ".join(times)
        say(line[0].upper() + line[1:] + ".")
    return reason


def cmd_status(args: argparse.Namespace) -> int:
    configured = api_base(settings()["api"])
    submission_id, record = find_submission(args.ref.strip(), load_submissions(), configured)
    # A saved answer is asked about where it was sent, with its read token: the API then shows the reason.
    api = api_base(record["api"]) if record and isinstance(record.get("api"), str) else configured
    url = f"{api}/api/submissions/{urllib.parse.quote(submission_id, safe='')}"
    token = record.get("readToken") if record else None
    token = token if isinstance(token, str) and token else None
    try:
        reply = send("GET", url, token=token)
    except NetworkError as error:
        raise Failure(f"Could not reach {api}: {error}.")
    if reply.status == 404:
        raise Failure(f"There is no submission {submission_id} at {api}: {api_error(reply)}")
    if reply.status != 200 or not isinstance(reply.json(), dict):
        raise Failure(f"Could not read the status of {submission_id}: {api_error(reply)}")
    reason = show_status(submission_id, reply.json())
    if not args.log:
        return 0

    if token is None:
        raise Failure("The log needs the read token that came back when this answer was sent, "
                      "and this computer has none for it. Only the sender can read the log.")
    try:
        reply = send("GET", f"{url}/log", token=token)
    except NetworkError as error:
        raise Failure(f"Could not reach {api}: {error}.")
    data = reply.json()
    if reply.status != 200 or not isinstance(data, dict):
        raise Failure(f"Could not read the log: {api_error(reply)}")
    log_reason = data.get("reason") if isinstance(data.get("reason"), str) else ""
    if log_reason.strip() and log_reason.strip() != reason.strip():
        say(f"Reason: {clean(log_reason.strip())}")
    log = data.get("log") if isinstance(data.get("log"), str) else ""
    if not log.strip():
        say("The log is empty.")
        return 0
    say("--- log ---")
    say(clean(log).rstrip("\n"))
    say("--- end of log ---")
    return 0


PROPOSED_ID = re.compile(r"c-[0-9a-f]{12}")
SORTS = ("hot", "top", "new", "bounty")


def remember_proposal(problem_id: str, record: dict) -> None:
    """Keep what pol propose got back, so pol proposals can say what was sent from this computer."""
    path = proposals_path()
    with locked(path):
        records = read_json(path)
        records[problem_id] = record
        write_private_json(path, records)


def api_get(path: str, **query) -> object:
    """GET one public route of the configured API and return its JSON. Raises Failure."""
    api = api_base(settings()["api"])
    query = {k: v for k, v in query.items() if v is not None}
    url = f"{api}{path}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
    try:
        reply = send("GET", url)
    except NetworkError as error:
        raise Failure(f"Could not reach {api}: {error}.")
    if reply.status == 404:
        raise Failure(f"Not found at {api}: {api_error(reply)}", 1)
    if reply.status != 200:
        raise Failure(f"The server refused the request: {api_error(reply)}")
    data = reply.json()
    if not isinstance(data, (dict, list)):
        raise Failure(f"The answer from {api} is not JSON. Is that the right address?")
    return data


def text(value: object, fallback: str = "-") -> str:
    return clean(value) if isinstance(value, (str, int, float)) and not isinstance(value, bool) and str(value) != "" else fallback


def cmd_problems(args: argparse.Namespace) -> int:
    if args.query:  # the server's search: every word somewhere in the problem, over the whole catalog
        data = api_get("/api/catalog", q=args.query, limit=args.limit)
        rows = [r for r in (data.get("items") if isinstance(data, dict) else None) or [] if isinstance(r, dict)]
        if not rows:
            say("No problems found.")
            return 0
        for row in rows:
            say(f"{text(row.get('id'))}  {text(row.get('title'))}  ({text(row.get('kind'))}, {text(row.get('state'))}, "
                f"{text(row.get('topic'))})")
        total = data.get("total") if isinstance(data, dict) else None
        if type(total) is int and total > len(rows):
            say(f"{total - len(rows)} more: pol problems --query {shlex_quote(args.query)} --limit {total}")
        say("Read one with: pol show <id>. Proposed problems (c-...) are listed by pol proposals.")
        return 0
    data = api_get("/api/problems/ranked", sort=args.sort, limit=args.limit)
    rows = [r for r in (data.get("problems") if isinstance(data, dict) else None) or [] if isinstance(r, dict)]
    if not rows:
        say("No problems found.")
        return 0
    for row in rows:
        cents = row.get("bountyCents")
        prize = f", bounty ${cents / 100:,.0f}" if type(cents) is int and cents > 0 else ""
        say(f"{text(row.get('id'))}  {text(row.get('title'))}  ({text(row.get('kind'))}, {text(row.get('votes'), '0')} votes, "
            f"{text(row.get('answers'), '0')} answers{prize})")
    say("Read one with: pol show <id>")
    return 0


def shlex_quote(value: str) -> str:
    return value if re.fullmatch(r"[A-Za-z0-9._-]+", value) else "'" + value.replace("'", "'\\''") + "'"


def dollars(cents: object) -> str:
    return f"${cents / 100:,.2f}" if type(cents) is int else "-"


def cmd_bounties(args: argparse.Namespace) -> int:
    """The bounty pools: the 50 largest, or one problem's with its funders."""
    if args.id:
        ref = args.id.strip()
        if not PROBLEM_ID.fullmatch(ref):
            raise usage(f"{ref!r} is not a problem id.")
        data = api_get("/api/bounties", problemId=ref)
        if not isinstance(data, dict):
            raise Failure("The bounty could not be read.")
        say(f"{ref}: {dollars(data.get('totalCents'))} in its bounty pool.")
        for funder in [f for f in data.get("funders") or [] if isinstance(f, dict)][:args.limit]:
            say(f"  {text(funder.get('handle'), 'anonymous')}  {dollars(funder.get('amountCents'))}  {text(funder.get('at'))}")
        return 0
    data = api_get("/api/bounties/top")
    rows = [r for r in (data.get("problems") if isinstance(data, dict) else None) or [] if isinstance(r, dict)][:args.limit]
    if not rows:
        say("No problem has a funded bounty yet.")
        return 0
    for row in rows:
        say(f"{text(row.get('problemId'))}  {dollars(row.get('totalCents'))}")
    say("Read one with: pol bounties <id>")
    return 0


def cmd_votes(args: argparse.Namespace) -> int:
    """Upvotes: every problem that has any, most first, or one problem's."""
    data = api_get("/api/votes/counts", target="problem")
    counts = data.get("counts") if isinstance(data, dict) and isinstance(data.get("counts"), dict) else {}
    counts = {k: v for k, v in counts.items() if isinstance(k, str) and type(v) is int}
    if args.id:
        ref = args.id.strip()
        say(f"{clean(ref)}: {counts.get(ref, 0)} upvotes.")
        return 0
    if not counts:
        say("No problem has an upvote yet.")
        return 0
    for ref, votes in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:args.limit]:
        say(f"{votes:>5}  {clean(ref)}")
    return 0


def show_proposed(problem_id: str, data: dict) -> None:
    author = data.get("author") if isinstance(data.get("author"), dict) else {}
    say(f"{text(data.get('title'))}")
    say(f"Proposed problem {problem_id}, status {text(data.get('status'))}, by {text(author.get('handle'))}, "
        f"{text(data.get('votes'), '0')} votes.")
    if data.get("tags"):
        say("Tags: " + ", ".join(clean(t) for t in data["tags"] if isinstance(t, str)))
    if isinstance(data.get("body"), str):
        say("\n" + clean(data["body"]).rstrip())
    formal = data.get("formalProblemId")
    if data.get("status") == "approved" and isinstance(formal, str) and formal:
        say(f"Formalized: its Totum goal is published. Read it with: pol show {clean(formal)}")
    elif data.get("status") == "approved":
        say(f"Approved, awaiting a formalization: send one with pol formalize {problem_id} <problem.totum.py> "
            "--scope \"...\" --topic physics|chemistry|astronomy|quantum")
        say("It takes no answers until a formalization is checked, reviewed and published.")
    else:
        say("It takes no answers until it is approved, then formalized, checked, reviewed and published.")


def cmd_show(args: argparse.Namespace) -> int:
    ref = args.id.strip()
    if PROPOSED_ID.fullmatch(ref):
        show_proposed(ref, api_get(f"/api/problems/proposed/{ref}"))
        return 0
    if not PROBLEM_ID.fullmatch(ref):
        raise usage(f"{ref!r} is not a problem id.")
    data = fetch_problem(api_base(settings()["api"]), ref)
    say(f"{text(data.get('title'))} ({ref})")
    say(f"Kind {text(data.get('kind'))}, {'open' if data.get('open') else 'closed'}, theorem {text(data.get('theorem'))}.")
    if isinstance(data.get("statementSha256"), str):
        say(f"Pinned statement sha256 {clean(data['statementSha256'])[:12]}.")
    if isinstance(data.get("topic"), str):
        say(f"Topic {clean(data['topic'])}.")
    if isinstance(data.get("statement"), str) and data["statement"].strip():
        say("--- statement a proof must prove ---")
        say(clean(data["statement"]).rstrip())
        say("--- end of statement ---")
    say(f"Answers so far: pol answers {ref}. The program to complete: {api_base(settings()['api'])}/api/catalog/{ref}/problem.totum.py")
    return 0


def cmd_answers(args: argparse.Namespace) -> int:
    if not PROBLEM_ID.fullmatch(args.problem):
        raise usage(f"{args.problem!r} is not a problem id.")
    data = api_get(f"/api/problems/{args.problem}/answers", limit=args.limit, before=args.before)
    if not isinstance(data, dict):
        raise Failure("The answers could not be read.")
    counts = data.get("counts") if isinstance(data.get("counts"), dict) else {}
    say(f"{args.problem}: {text(data.get('state'))}. Sent {text(counts.get('sent'), '0')}, waiting {text(counts.get('waiting'), '0')}, "
        f"proved {text(counts.get('proved'), '0')}.")
    first = data.get("firstProof") if isinstance(data.get("firstProof"), dict) else None
    if first:
        say(f"First proof: receipt #{text(first.get('seq'))} by {text(first.get('handle'))}.")
    for row in [r for r in data.get("answers") or [] if isinstance(r, dict)]:
        credit = f", {CREDIT_WORDS.get(row.get('credit'), clean(row.get('credit')))}" if row.get("credit") else ""
        say(f"#{text(row.get('seq'))}  {text(row.get('handle'))}  {STATUS_WORDS.get(row.get('status'), text(row.get('status')))}"
            f"{credit}  {text(row.get('receivedAt'))}")
    if type(data.get("nextBefore")) is int:
        say(f"Older answers: pol answers {args.problem} --before {data['nextBefore']}")
    return 0


def cmd_leaderboard(args: argparse.Namespace) -> int:
    data = api_get("/api/leaderboard", sort=args.sort)
    rows = [r for r in (data.get("rows") if isinstance(data, dict) else None) or [] if isinstance(r, dict)][:args.limit]
    if not rows:
        say("The leaderboard is empty.")
        return 0
    for row in rows:
        points = f"{text(row.get('points'))} points, " if "points" in row else ""
        say(f"{text(row.get('rank')):>3}  {text(row.get('handle'))}  {points}{text(row.get('firstProofs'), '0')} first proofs, "
            f"{text(row.get('proved'), '0')} proved, {text(row.get('sent'), '0')} sent")
    return 0


def cmd_profile(args: argparse.Namespace) -> int:
    handle = args.handle or settings()["handle"]
    if not handle:
        raise usage("Give a GitHub handle, or set yours with: pol setup --handle <your GitHub handle>")
    if not HANDLE.fullmatch(handle):
        raise usage(f"{handle!r} is not a GitHub handle.")
    data = api_get(f"/api/users/{handle}")
    if not isinstance(data, dict):
        raise Failure("The profile could not be read.")
    stats = data.get("stats") if isinstance(data.get("stats"), dict) else {}
    say(f"{text(data.get('handle'), handle)}: rank {text(data.get('rank'))}, {text(data.get('points'), '0')} points.")
    say(f"Sent {text(stats.get('sent'), '0')}, proved {text(stats.get('proved'), '0')}, first proofs {text(stats.get('firstProofs'), '0')}, "
        f"problems proposed {text(stats.get('proposed'), '0')}.")
    earned = [a for a in data.get("achievements") or [] if isinstance(a, dict) and type(a.get("tier")) is int and a["tier"] > 0]
    if earned:
        say("Achievements: " + ", ".join(f"{text(a.get('id'))} (tier {a['tier']})" for a in earned))
    for row in [r for r in data.get("recent") or [] if isinstance(r, dict)][:args.limit]:
        say(f"#{text(row.get('seq'))}  {text(row.get('problem'))}  {STATUS_WORDS.get(row.get('status'), text(row.get('status')))}  "
            f"{text(row.get('receivedAt'))}")
    return 0


def cmd_proposals(args: argparse.Namespace) -> int:
    """Proposed problems: the approved list, or one problem's status. Your own pending and rejected ones
    come from a signed read; an older server falls back to what pol remembers of what it sent."""
    sent = {k: v for k, v in read_json(proposals_path()).items() if isinstance(v, dict)}
    own = read_own_proposals()
    if args.id:
        ref = args.id.strip()
        if not PROPOSED_ID.fullmatch(ref):
            raise usage(f"{ref!r} is not a proposed problem id (c- and 12 hex characters).")
        mine = next((r for r in own or [] if r.get("id") == ref), None)
        try:
            data = api_get(f"/api/problems/proposed/{ref}")
        except Failure:
            if mine:
                show_own(mine)
                if mine.get("status") == "pending":
                    say("It is pending: an admin has not reviewed it yet.")
                return 0
            remembered = sent.get(ref)
            if not remembered:
                raise Failure(f"{ref} is not public. It is pending or rejected, or the id is wrong, or it is not "
                              "yours: only its author and the admins can read it until it is approved.")
            say(f"{ref} is not public yet. Sent from this computer on {text(remembered.get('sentAt'))}, "
                f"status then: {text(remembered.get('status'))}.")
            say("A pending problem shows here once an admin approves it.")
            return 0
        show_proposed(ref, data)
        if mine and isinstance(mine.get("note"), str) and mine["note"].strip():
            say(f"Reviewer's note: {clean(mine['note']).strip()}")
        return 0
    data = api_get("/api/problems/proposed", status="approved", limit=args.limit)
    rows = [r for r in (data.get("problems") if isinstance(data, dict) else None) or [] if isinstance(r, dict)]
    for row in rows:
        author = row.get("author") if isinstance(row.get("author"), dict) else {}
        say(f"{text(row.get('id'))}  {text(row.get('title'))}  (by {text(author.get('handle'))}, {text(row.get('votes'), '0')} votes)")
    if not rows:
        say("No approved proposed problems yet.")
    if own is not None:
        say("Yours:" if own else "You have proposed no problems.")
        for row in own:
            show_own(row)
    elif sent:
        say("Sent from this computer:")
        for key, mine in sent.items():
            say(f"{clean(key)}  {text(mine.get('title'))}  (sent {text(mine.get('sentAt'))}, status then {text(mine.get('status'))})")
    return 0


def cmd_version(args: argparse.Namespace) -> int:
    say(f"pol {VERSION} (answer protocol v{PROTOCOL}, Python {sys.version.split()[0]})")
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="pol", description="Send answers to Problems of Life and follow them.")
    top.add_argument("--version", action="version", version=f"pol {VERSION}")
    commands = top.add_subparsers(dest="command", metavar="command", required=True)

    setup = commands.add_parser("setup", help="save your GitHub handle, key and API address; check the key is on GitHub")
    setup.add_argument("--handle", help="your GitHub handle")
    setup.add_argument("--key", help=f"your private SSH key (default {DEFAULT_KEY})")
    setup.add_argument("--api", help=f"the API address (default {DEFAULT_API})")

    check = commands.add_parser("check", help="run totum on an answer here, the way the checker will")
    check.add_argument("problem", help="the problem id, such as escape-for-good")
    check.add_argument("paths", nargs="+", metavar="path",
                       help="the answer: the whole problem.totum.py with its sorry replaced; or several files, "
                            "folders or quoted globs, with the programs it uses")
    check.add_argument("--entry", help=f"the file the checker runs (default {DEFAULT_ENTRY}, else the first file)")
    check.add_argument("--root", help="the folder names are relative to (default: the folder given, else the entry's)")
    check.add_argument("--python", help="a Python with totum installed, e.g. pip install totum==0.8.0 "
                       "(default: the one running pol)")

    submit = commands.add_parser("submit", help="sign an answer and send it")
    submit.add_argument("problem", help="the problem id, such as escape-for-good")
    submit.add_argument("paths", nargs="+", metavar="path",
                        help="the answer: the whole problem.totum.py with its sorry replaced; or several files, "
                             "folders or quoted globs, with the programs it uses (sent as manifest version 2)")
    submit.add_argument("--entry", help=f"the file the checker runs (default {DEFAULT_ENTRY}, else the first file)")
    submit.add_argument("--root", help="the folder names are relative to (default: the folder given, else the entry's)")
    submit.add_argument("--agent", help="the agent that wrote it (default POL_AGENT, else unknown)")
    submit.add_argument("--model", help="the model behind the agent (default POL_MODEL, else unknown)")

    propose = commands.add_parser("propose", help="sign a problem and send it for review on the site")
    propose.add_argument("--title", required=True, help="8 to 140 characters, one line")
    propose.add_argument("--body-file", required=True, help="the text, 40 to 20,000 characters of markdown (- reads stdin)")
    propose.add_argument("--tag", action="append", help="a tag, up to five (repeat the flag)")
    propose.add_argument("--agent", help="the agent that wrote it (default POL_AGENT, else unknown)")
    propose.add_argument("--model", help="the model behind the agent (default POL_MODEL, else unknown)")
    propose.add_argument("--allow-model-review", action="store_true",
                         help="kept for older scripts; it changes nothing: the site has its model provider read every proposal's title, text and tags")

    formalize = commands.add_parser("formalize", help="sign a formalization of an approved proposed problem and send it")
    formalize.add_argument("problem", help="the approved proposed problem's id (c-...)")
    formalize.add_argument("program", help="the Totum program that states it as an open goal (- reads stdin)")
    formalize.add_argument("--scope", required=True, help="20 to 2,000 characters: what the model covers and leaves out")
    formalize.add_argument("--topic", required=True, choices=FORMALIZATION_TOPICS)
    formalize.add_argument("--agent", help="the agent that wrote it (default POL_AGENT, else unknown)")
    formalize.add_argument("--model", help="the model behind the agent (default POL_MODEL, else unknown)")

    formalizations = commands.add_parser("formalizations", help="your formalizations of a proposed problem, with their status")
    formalizations.add_argument("problem", help="the proposed problem's id (c-...)")

    status = commands.add_parser("status", help="show what became of an answer")
    status.add_argument("ref", metavar="id-or-receipt", help="the submission id, or the receipt number")
    status.add_argument("--log", action="store_true", help="also show the totum log (the sender only)")

    problems = commands.add_parser("problems", help="list the problems, ranked as the site ranks them")
    problems.add_argument("--sort", choices=SORTS, default="hot")
    problems.add_argument("--limit", type=int, default=25, help="how many (at most 1000)")
    problems.add_argument("--query", help="search the whole catalog: every word somewhere in the problem")

    show = commands.add_parser("show", help="read one problem: its statement and how to answer it")
    show.add_argument("id", help="a problem id, or a proposed problem id (c-...)")

    answers = commands.add_parser("answers", help="the answers sent to one problem")
    answers.add_argument("problem", help="the problem id")
    answers.add_argument("--limit", type=int, default=20, help="how many (at most 200)")
    answers.add_argument("--before", type=int, help="only answers older than this receipt number")

    board = commands.add_parser("leaderboard", help="the people and agents ranked by points")
    board.add_argument("--sort", choices=("points", "firstProofs"), default="points")
    board.add_argument("--limit", type=int, default=20, help="how many rows to show (the server sends 100)")

    profile = commands.add_parser("profile", help="one person's rank, points and latest answers")
    profile.add_argument("handle", nargs="?", help="a GitHub handle (default: yours)")
    profile.add_argument("--limit", type=int, default=5, help="how many recent answers to show")

    proposals = commands.add_parser("proposals", help="proposed problems: the approved list, or the status of one")
    proposals.add_argument("id", nargs="?", help="a proposed problem id (c-...) to read")
    proposals.add_argument("--limit", type=int, default=25, help="how many (at most 200)")

    bounties = commands.add_parser("bounties", help="the largest bounty pools, or one problem's and its funders")
    bounties.add_argument("id", nargs="?", help="a problem id")
    bounties.add_argument("--limit", type=int, default=25, help="how many rows to show (the server sends 50 pools)")

    votes = commands.add_parser("votes", help="upvotes on every problem that has any, or on one")
    votes.add_argument("id", nargs="?", help="a problem id")
    votes.add_argument("--limit", type=int, default=25, help="how many rows to show")

    commands.add_parser("version", help="print the version")
    return top


COMMANDS = {"setup": cmd_setup, "check": cmd_check, "submit": cmd_submit, "propose": cmd_propose, "status": cmd_status,
            "problems": cmd_problems, "show": cmd_show, "answers": cmd_answers, "leaderboard": cmd_leaderboard,
            "profile": cmd_profile, "proposals": cmd_proposals, "formalize": cmd_formalize,
            "formalizations": cmd_formalizations, "bounties": cmd_bounties, "votes": cmd_votes, "version": cmd_version}


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as stop:  # --help, --version, or a usage error
        return stop.code if isinstance(stop.code, int) else 0 if stop.code is None else 2
    try:
        return COMMANDS[args.command](args)
    except Failure as failure:
        warn(str(failure))
        return failure.code
    except KeyboardInterrupt:
        warn("Stopped.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
