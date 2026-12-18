"""The checks for the batch judge. Needs totum installed (pinned in verifier/totum.txt).

  python verifier/test_batch_judge.py

It plays the untrusted job: it runs totum on answers and writes meta.json as the runner would.
It serves those outputs from a local web server, as presigned URLs would, and runs the batch judge
on all of them as one batch. Then it checks every verdict. Fails loudly on the first wrong one.
Takes about half a minute: one answer is built to be slow to check, and has to hit the limit.

With the pinned totum, the real proof must print exactly as statement.txt. With another totum,
the statement is what that totum prints, and a hand-built certificate that it refuses by itself
counts as refused. Either way the inputs name the totum commit installed here, as the server names
the one the runner used, because the judge refuses to judge with any other.
"""

import hashlib
import http.server
import importlib.metadata
import json
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

from totum import certificates

import batch_judge  # HERE is on sys.path when this runs as a script.
from judge import MAX_PROOFS_BYTES, normal, render

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
PROBLEM = "escape-for-good"
FIXTURES = HERE / "fixtures" / PROBLEM
TOTUM_COMMAND = Path(sys.executable).with_name("totum")
THEOREM = json.loads((REPO / "verifier" / "fixtures" / "problems" / PROBLEM / "problem.json").read_text())["theorem"]
STATEMENT = (REPO / "verifier" / "fixtures" / "problems" / PROBLEM / "statement.txt").read_text()
PIN = (HERE / "totum.txt").read_text().strip().rsplit("@", 1)[-1]
# The pin before 3ae335d, when totum's package and command were still `chemlean`.
OLD_PIN = "50ac9f027c666b5514ba87e1a7adbeb086b1dd38"
OLD_PIN_SPEC = f"git+https://github.com/tinyhumansai/totum@{OLD_PIN}"
NO_LINK = object()  # an output whose URL is null in the judge inputs
FROM_RUN = object()  # the proofs file that totum wrote
NOT_STORED = object()  # a log with a URL but no file behind it: the runner stopped before it ran the answer
# A log in other scripts, and a line break: the judge must send it back as it is, in UTF-8.
NOT_ASCII_LOG = "Ошибка: не доказано — 証明がありません ✓ é\nкрай 😀\n".encode()

# Three theorems about one motion, from totum's docs/specs/every-case.md: the last joins the other two,
# so its certificate uses two other statements. SHIFTED has one more theorem in front of them.
JOINED = '''from totum import *

far, speed = unknown("x", "m"), unknown("v", "m/s")
push, least = unknown("a", "m s^-2"), unknown("w", "m/s", above=0)
goal = unknown("L", "m")
motion = [(far, speed), (speed, push)]
{extra}

@theorem
def it_stays_fast():
    return lasts(motion, always=[], never_falls=[speed >= least], throughout=[push >= 0 * push])


@theorem
def a_fast_one_gets_there():
    return happens(far >= goal, motion, counts_down=goal - far, by=least, throughout=[speed >= least])


@theorem
def it_gets_there():
    return joined(
        [it_stays_fast, a_fast_one_gets_there],
        motion,
        once=[far >= goal],
        always=[speed >= least],
        start=[speed >= least],
        throughout=[push >= 0 * push],
    )
'''
SOMETHING_ELSE = '''
@theorem
def something_else():
    return lasts(motion, always=[], never_falls=[speed >= least], throughout=[push >= 0 * push])
'''
# A theorem about numbers: given one claim, it shows another.
GROWS = '''from totum import *

x = unknown("x")


@theorem
def grows():
    with given(x > 1):
        return show(x**2 > x)
'''
# Hand-built statements that conclude nothing. Both totum pins so far take them.
EMPTY_JOINED = {"rule": "joined", "atoms": [{"name": "R"}, {"name": "v"}], "rates": [[0, [["1", [[1, 1]]]]]],
                "links": [], "proofs": [], "always": [], "goal": [], "given": [], "start": [], "throughout": []}
NO_CONCLUSION = {"rule": "numbers", "atoms": [{"name": "x"}], "given": [[">", [["1", [[0, 1]]]]]],
                 "always": [], "proofs": []}


class Storage(http.server.BaseHTTPRequestHandler):
    """Answers GETs as storage answers presigned URLs: the file, a 404, or statuses planned for a path."""

    files: dict[str, bytes] = {}
    planned: dict[str, list[int]] = {}
    asked: list[str] = []

    def do_GET(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        Storage.asked.append(path)
        planned = Storage.planned.get(path)
        status = planned.pop(0) if planned else 200 if path in Storage.files else 404
        body = Storage.files[path] if status == 200 else b"<Error/>"
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # The judge stops reading at its cap.

    def log_message(self, *args: object) -> None:
        pass


def run_totum(source: str, folder: Path, name: str = "problem.totum.py") -> dict:
    """Run totum on an answer as the runner does, and return what it left behind."""
    folder.mkdir(parents=True)
    (folder / name).write_text(source)
    run = subprocess.run(
        [str(TOTUM_COMMAND), "--no-sorry", "--proofs", str(folder / "proofs.json"), str(folder / name)],
        capture_output=True, text=True, cwd=folder,
    )
    proofs = folder / "proofs.json"
    return {"code": run.returncode, "log": (run.stdout + run.stderr).encode(),
            "proofs": proofs.read_bytes() if proofs.is_file() else None}


def installed_totum() -> str | None:
    """The totum commit installed here, as pip recorded it. None if pip recorded none."""
    record = importlib.metadata.distribution("totum").read_text("direct_url.json") or "{}"
    return json.loads(record).get("vcs_info", {}).get("commit_id")


INSTALLED = installed_totum()
assert INSTALLED, "install totum from git (verifier/totum.txt): the judge refuses one with no commit"
TOTUM = f"git+https://github.com/tinyhumansai/totum@{INSTALLED}"


def inputs(answers: list, **changes) -> dict:
    """Judge inputs as the server sends them (protocol 4.3), naming the totum installed here."""
    return {"batchId": str(uuid.uuid4()), "totum": TOTUM, "answers": answers, **changes}


def text_of(proofs: bytes, theorem: str) -> str | None:
    """What the installed totum says a theorem shows, as the judges print it. None if it refuses the file."""
    checked = certificates.check(json.loads(proofs))
    if checked.problems:
        return None
    return next(render(name, shown) for name, shown in checked.theorems if name == theorem)


def edited(proofs: bytes, change) -> bytes:
    """The same proofs file, with `change` applied to its data."""
    data = json.loads(proofs)
    change(data)
    return json.dumps(data).encode()


def tamper(data: dict) -> None:
    """Change one number in the first `sum` step of the proof."""
    step = next(step for step in data["statements"][0]["proofs"][0] if step[0] == "sum")
    step[3][0][0] = "3" if step[3][0][0] == "2" else "2"


def slow(data: dict) -> None:
    """A bound of 10 to the power 99999999: Fraction works it out, which takes minutes."""
    atom = next(atom for atom in data["statements"][0]["atoms"] if "above" in atom)
    atom["above"] = "1e99999999"


def renamed(proofs: bytes, old: str, new: str) -> bytes:
    """The same proof with one unknown renamed. To the checker a name is only a label."""
    def change(data: dict) -> None:
        next(atom for atom in data["statements"][0]["atoms"] if atom.get("name") == old)["name"] = new
    return edited(proofs, change)


def certificate(statement: dict) -> bytes:
    """A hand-built proofs file: one statement, which the theorem shows."""
    return json.dumps({"format": 1, "theorems": [{"name": THEOREM, "file": "answer.totum.py", "shows": [0]}],
                       "statements": [statement]}).encode()


def forged(pinned: str) -> bytes:
    """A certificate that proves nothing, made to print as the pinned statement.

    One `joined` statement with no claims, whose one rate is an unknown named with the rest of the
    text, line breaks and all.
    """
    head, text = f"{THEOREM}\n  R changes at the rate ", normal(pinned)
    assert text.startswith(head), "the pinned statement no longer starts as this forgery expects"
    return certificate(dict(EMPTY_JOINED, atoms=[{"name": "R"}, {"name": text[len(head):]}]))


class Batch:
    """The judge inputs of one batch, with each answer's outputs put into storage."""

    def __init__(self, base: str, statement: str) -> None:
        self.base, self.statement, self.answers, self.names = base, statement, [], []

    def add(self, name: str, run: dict, *, meta: dict | None = None, proofs: object = FROM_RUN,
            theorem: str = THEOREM, statement: str | None = None, attempt: int = 1,
            log: object = None, no_meta: object = None) -> str:
        """Add one answer. `meta` changes the runner's meta.json; `no_meta` is NO_LINK or "404".

        `proofs` is bytes, None for a file that is not in storage, or NO_LINK. `log` is bytes, None for
        the run's log, or NOT_STORED.
        """
        answer_id = secrets.token_hex(16)
        proofs = run["proofs"] if proofs is FROM_RUN else proofs
        log = run["log"] if log is None else None if log is NOT_STORED else log
        written = {"v": 1, "submission": answer_id, "attempt": attempt, "exitCode": run["code"],
                   "timedOut": False, "oomKilled": False, "wallMs": 700,
                   "proofsBytes": 0 if proofs in (None, NO_LINK) else len(proofs),
                   "logBytes": 0 if log is None else len(log), "infra": None, **(meta or {})}
        outputs = {}
        for kind, body in (("meta", json.dumps(written).encode()), ("log", log), ("proofs", proofs)):
            if (kind == "meta" and no_meta is NO_LINK) or body is NO_LINK:
                outputs[kind] = None
                continue
            path = f"/results/{answer_id}/{attempt}/{kind}"
            if body is not None and not (kind == "meta" and no_meta == "404"):
                Storage.files[path] = body
            outputs[kind] = f"{self.base}{path}?X-Amz-Signature={secrets.token_hex(16)}"
        self.answers.append({"id": answer_id, "attempt": attempt, "problem": PROBLEM, "kind": "pipeline-test",
                             "theorem": theorem, "statement": statement or self.statement, "outputs": outputs})
        self.names.append(name)
        return answer_id

    def path(self, name: str, kind: str) -> str:
        """The storage path of one output of an answer."""
        answer = self.answers[self.names.index(name)]
        return f"/results/{answer['id']}/{answer['attempt']}/{kind}"


def judge(tmp: Path, given: object, raw: str | None = None) -> tuple[subprocess.CompletedProcess, dict | None]:
    """Run the batch judge as judge.yml does, and return its run and its verdicts file."""
    inputs_file, out = tmp / "inputs.json", tmp / "verdicts.json"
    inputs_file.write_text(raw if raw is not None else json.dumps(given), encoding="utf-8")
    out.unlink(missing_ok=True)
    run = subprocess.run(
        [sys.executable, str(HERE / "batch_judge.py"), "--inputs", str(inputs_file), "--out", str(out)],
        capture_output=True, text=True, encoding="utf-8", timeout=600,
    )
    assert not out.with_name(out.name + ".part").exists(), "the judge left a half-written verdicts file"
    return run, json.loads(out.read_bytes().decode("utf-8")) if out.exists() else None


def units(text: str) -> int:
    """A text's length as JavaScript counts it."""
    return len(text.encode("utf-16-le")) // 2


def check_shape(verdicts: dict, batch: Batch) -> None:
    """Protocol 4.4 with `wallMs`, and what the API takes."""
    assert set(verdicts) == {"verdicts"}, f"the verdicts file has other keys: {set(verdicts)}"
    assert len(verdicts["verdicts"]) == len(batch.answers), "not one verdict for each answer"
    fields = {"id", "attempt", "result", "reason", "certFingerprint", "provedInstead", "logTail", "wallMs"}
    for verdict, answer, name in zip(verdicts["verdicts"], batch.answers, batch.names, strict=True):
        assert set(verdict) in (fields, fields | {"ran"}), f"{name}: fields {set(verdict)}"
        if "ran" in verdict:  # only ever false, and only when the check could not run
            assert verdict["ran"] is False and verdict["result"] == "infra_error", f"{name}: ran {verdict['ran']!r}"
        assert verdict["id"] == answer["id"] and verdict["attempt"] == answer["attempt"], f"{name}: id or attempt"
        assert verdict["result"] in ("proved", "not_proved", "infra_error"), f"{name}: {verdict['result']}"
        assert isinstance(verdict["reason"], str) and 0 < units(verdict["reason"]) <= 2_000, f"{name}: reason"
        if verdict["result"] == "proved":
            assert re.fullmatch(r"[0-9a-f]{64}", verdict["certFingerprint"]), f"{name}: fingerprint"
        else:
            assert verdict["certFingerprint"] is None, f"{name}: a fingerprint without a proof"
        assert verdict["provedInstead"] is None or 0 < units(verdict["provedInstead"]) <= 20_000, f"{name}: provedInstead"
        assert isinstance(verdict["logTail"], str) and units(verdict["logTail"]) <= 3_000, f"{name}: logTail"
        wall = verdict["wallMs"]
        assert wall is None or (type(wall) is int and 0 <= wall <= 86_400_000), f"{name}: wallMs {wall!r}"
    print("ok  the verdicts file has the fields of protocol 4.4, wallMs and ran, within the API's limits")


def expect(by_name: dict, name: str, result: str, reason_has: str, note: str = "") -> dict:
    verdict = by_name[name]
    assert verdict["result"] == result, f"{name}: got {verdict['result']}: {verdict['reason']}"
    assert reason_has in verdict["reason"], f"{name}: reason should mention {reason_has!r}, got: {verdict['reason']}"
    print(f"ok  {name}: {result}{note}")
    return verdict


def expect_refused(by_name: dict, name: str, proofs: bytes, ours: str) -> dict:
    """A hand-built certificate is not proved. A newer totum refuses some itself; the judge refuses the rest."""
    if text_of(proofs, THEOREM) is None:
        return expect(by_name, name, "not_proved", "certificate checker refused", " (refused by totum)")
    return expect(by_name, name, "not_proved", ours, " (refused by the judge)")


def check_fingerprint_rules(proof: bytes, base: bytes, shifted: bytes) -> None:
    """What the fingerprint covers (protocol 5.2), on real proofs files and on hand-built ones."""
    def of(proofs: bytes, theorem: int, change=lambda data: None) -> str:
        data = json.loads(edited(proofs, change))
        return batch_judge.fingerprint(data, data["theorems"][theorem])

    # With nothing else in the file, the certificate is its one statement.
    data = json.loads(proof)
    entry = {"name": THEOREM, "shows": [0], "statements": [data["statements"][0]]}
    wanted = hashlib.sha256(json.dumps(entry, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert of(proof, 0) == wanted, "the fingerprint is not the sha256 of the canonical certificate"
    print("ok  the fingerprint is the sha256 of the canonical JSON of the theorem's certificate")

    # it_gets_there is theorem 2 in `base` and theorem 3 in `shifted`, and joins the two before it.
    first = of(base, 2)
    assert of(shifted, 3) == first, "a theorem in front changed the fingerprint"
    assert of(base, 2, lambda d: d["theorems"][2].update(file="/elsewhere/a.totum.py")) == first, "the path changed it"
    assert of(shifted, 3, lambda d: d["statements"][0].update(junk=1)) == first, "a statement it does not use changed it"
    assert of(base, 2, lambda d: d["statements"][0].update(junk=1)) != first, "a statement it uses did not change it"
    assert of(base, 2, lambda d: d["theorems"][2].update(name="other")) != first, "its name did not change it"
    assert of(base, 0) != first

    # A statement used through a `use` or a `kept` step is part of the certificate too.
    for step in (["use", 0, 0, [], [], []], ["kept", 0, 0, "start", [], [], []]):
        def made(number: str) -> dict:
            used = {"rule": "repeats", "always": [[">", [[number, []]]]]}
            using = {"rule": "repeats", "always": [[">", [["1", []]]]], "proofs": [{"steps": [step], "into": []}]}
            return {"theorems": [{"name": "t", "file": "f", "shows": [1]}], "statements": [used, using]}
        assert batch_judge.closure(made("1"), made("1")["theorems"][0]) == [0, 1], f"a {step[0]} step is not followed"
        one, two = made("1"), made("2")
        assert batch_judge.fingerprint(one, one["theorems"][0]) != batch_judge.fingerprint(two, two["theorems"][0])
    steps = getattr(certificates, "_STEPS", None)
    assert steps is not None, "totum no longer lists its steps in _STEPS: check batch_judge.NAMING_STEPS by hand"
    unknown = set(steps) - batch_judge.KNOWN_STEPS
    assert not unknown, (f"totum has steps that batch_judge.py does not know: {sorted(unknown)}. If one names a "
                         "statement, add it to NAMING_STEPS; then add them all to KNOWN_STEPS.")
    print("ok  the fingerprint covers the statements a theorem uses, and nothing else in the file")


def check_trust_rules() -> None:
    """distrust() itself, on statements that totum would not write."""
    def why(atoms: list, lines: tuple = ("so: x > 0",), name: str = THEOREM, always: tuple = ([">", []],),
            goal: tuple = ()) -> str | None:
        data = {"statements": [{"rule": "numbers", "atoms": atoms, "always": list(always), "goal": list(goal)}]}
        return batch_judge.distrust(name, data, {"name": name, "shows": [0]}, [list(lines)])

    assert why([{"name": "x"}, {"name": "G M"}, {"name": "c" * 40}]) is None, "plain names were refused"
    assert "not plain" in why([{"name": "x"}, {"whole": "n'"}]), "the name of a whole unknown is printed too"
    assert "two unknowns" in why([{"name": "x"}, {"whole": "x"}])
    assert "not plain" in why([{"name": "x"}], name=THEOREM + "\n")
    # A theorem name may have up to 80 characters, an unknown's up to 40 (#88).
    assert why([{"name": "x"}], name="t" * 80) is None, "an 80-character theorem name was refused"
    assert "at most 80 characters" in why([{"name": "x"}], name="t" * 81)
    assert "at most 40 characters" in why([{"name": "x" * 41}], name="t" * 80)
    assert "control character" in why([{"name": "x"}], lines=("so: x\t> 0",))
    assert "concludes nothing" in why([{"name": "x"}], always=())
    assert why([{"name": "x"}], always=(), goal=([">", []],)) is None, "a goal is a conclusion"
    print("ok  trust: plain names, also of whole unknowns, one name for each, no control characters, a conclusion")


def main() -> None:
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Storage)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            run_checks(tmp, base)
        finally:
            server.shutdown()
            server.server_close()
    print("batch judge checks: ok")


def run_checks(tmp: Path, base: str) -> None:
    # The untrusted job: real totum runs. The same proof twice, at other paths and names.
    proof = run_totum((FIXTURES / "correct.totum.py").read_text(), tmp / "proof")
    again = run_totum((FIXTURES / "correct.totum.py").read_text(), tmp / "again" / "deeper", "answer.totum.py")
    returns_true = run_totum((FIXTURES / "wrong.totum.py").read_text(), tmp / "returns-true")
    still_open = run_totum((REPO / "verifier" / "fixtures" / "problems" / PROBLEM / "problem.totum.py").read_text(), tmp / "still-open")
    joined = run_totum(JOINED.format(extra=""), tmp / "joined")
    shifted = run_totum(JOINED.format(extra=SOMETHING_ELSE), tmp / "shifted")
    grows = run_totum(GROWS, tmp / "grows")
    assert proof["code"] == again["code"] == returns_true["code"] == joined["code"] == shifted["code"] == 0
    assert grows["code"] == 0 and still_open["code"] == 1, "a sorry left in should make totum fail"
    assert json.loads(shifted["proofs"])["theorems"][3]["shows"] == [3], "SHIFTED no longer shifts anything"

    # The statement to prove. With the pinned totum it is statement.txt, which must be what it prints.
    shown = text_of(proof["proofs"], THEOREM)
    if INSTALLED == PIN:
        assert normal(shown) == normal(STATEMENT), "the pinned totum does not print the real proof as statement.txt"
        pinned = STATEMENT
        print("ok  the pinned totum prints the real proof exactly as statement.txt")
    else:
        pinned = shown
        print(f"note: totum here is {INSTALLED[:7]}, not the pin {PIN[:7]}: the statement is its own text")

    check_fingerprint_rules(proof["proofs"], joined["proofs"], shifted["proofs"])
    check_trust_rules()

    padded = proof["proofs"] + b" " * (MAX_PROOFS_BYTES + 1 - len(proof["proofs"]))
    marker = "LOG-MARKER-" + secrets.token_hex(4)
    long_log = (marker + "\n" + "x" * 10_000 + "\nthe end\n").encode()
    batch = Batch(base, pinned)
    batch.add("a real proof", proof)
    batch.add("the same proof, run again", again)
    batch.add("return True", returns_true)
    batch.add("another statement", proof, statement=f"{THEOREM}\n  something else")
    batch.add("tampered proofs file", proof, proofs=edited(proof["proofs"], tamper))
    batch.add("proofs file not JSON", proof, proofs=b"{not json")
    batch.add("proofs file over the cap", proof, proofs=padded)
    batch.add("proofs file cut by the runner", proof, proofs=padded[:MAX_PROOFS_BYTES],
              meta={"proofsBytes": 7_000_000})
    batch.add("no proofs file", proof, proofs=NO_LINK)
    batch.add("proofs file not in storage", proof, proofs=None)
    batch.add("meta.json not in storage", proof, no_meta="404")
    batch.add("no meta.json link", proof, no_meta=NO_LINK)
    batch.add("infra set", proof, meta={"infra": "docker_error", "exitCode": None})
    # The runner's own setup failed, so it ran no answer: meta.json is all it uploads (run_batch.finish).
    batch.add("the runner's setup failed", proof, proofs=None, log=NOT_STORED,
              meta={"infra": "docker_error", "exitCode": None, "wallMs": 0, "started": False})
    batch.add("infra after it ran", proof, meta={"infra": "output_read_failed", "exitCode": 1, "wallMs": 0})
    # Started, then the runner failed before it had an exit code (docker wait, inspect, reading /out):
    # the answer's code may have run, so the try counts.
    batch.add("infra after it started, no exit code", proof, proofs=None, log=NOT_STORED,
              meta={"infra": "output_read_failed", "exitCode": None, "wallMs": 0, "started": True})
    # A runner that does not say whether the answer started: the try counts.
    batch.add("infra from a runner that does not say", proof, proofs=None, log=NOT_STORED,
              meta={"infra": "docker_error", "exitCode": None, "wallMs": 0})
    batch.add("a setup failure of another answer", proof, proofs=None, log=NOT_STORED,
              meta={"submission": "0" * 32, "infra": "docker_error", "exitCode": None, "wallMs": 0, "started": False})
    batch.add("meta.json of another answer", proof, meta={"submission": "0" * 32})
    batch.add("a log that is not ASCII", still_open, log=NOT_ASCII_LOG)
    batch.add("sorry left in", still_open)
    batch.add("source refused", still_open, meta={"started": False})
    batch.add("timed out", proof, meta={"timedOut": True, "exitCode": 137}, log=long_log)
    batch.add("out of memory", proof, meta={"oomKilled": True, "exitCode": 137}, log=("😀" * 5_000).encode())
    batch.add("slow to check", proof, proofs=edited(proof["proofs"], slow))
    batch.add("storage fails once", proof, attempt=2)
    batch.add("storage refuses", proof)
    batch.add("joined", joined, theorem="it_gets_there", statement=text_of(joined["proofs"], "it_gets_there"))
    batch.add("joined, behind another theorem", shifted, theorem="it_gets_there",
              statement=text_of(joined["proofs"], "it_gets_there"))
    batch.add("the real proof of a theorem about numbers", grows, theorem="grows",
              statement=text_of(grows["proofs"], "grows"))
    batch.add("wallMs below zero", proof, meta={"wallMs": -1})
    batch.add("wallMs over a day", proof, meta={"wallMs": 86_400_001})
    # Hand-built certificates. Each is pinned to its own text where totum takes it, so that only the
    # judge's own checks stand between it and a proof.
    crafted = {
        "a forgery that prints as the pinned statement": forged(pinned),
        "a name with >": renamed(proof["proofs"], "c", "c > 0 and c"),
        "a name that prints like another": renamed(proof["proofs"], "c", "w "),
        "two unknowns with one name": renamed(proof["proofs"], "c", "w"),
        "a name with a prime": renamed(proof["proofs"], "c", "c'"),
        "a name of 41 characters": renamed(proof["proofs"], "c", "c" * 41),
        "an empty joined statement": certificate(EMPTY_JOINED),
        "a statement about numbers with no conclusion": certificate(NO_CONCLUSION),
    }
    for name, proofs in crafted.items():
        batch.add(name, proof, proofs=proofs, statement=text_of(proofs, THEOREM) or pinned)
    forgery = text_of(crafted["a forgery that prints as the pinned statement"], THEOREM)
    assert forgery is None or normal(forgery) == normal(pinned), "the forgery should print as the pinned statement"
    Storage.planned[batch.path("storage fails once", "meta")] = [503]
    Storage.planned[batch.path("storage refuses", "proofs")] = [403]

    started = time.monotonic()
    run, verdicts = judge(tmp, inputs(batch.answers))
    seconds = time.monotonic() - started
    assert run.returncode == 0 and verdicts is not None, f"the judge failed: {run.returncode}\n{run.stdout}{run.stderr}"
    check_shape(verdicts, batch)
    by_name = dict(zip(batch.names, verdicts["verdicts"], strict=True))

    # The file is the body of the POST: compact, and UTF-8 as it is, not \u escapes.
    raw = (tmp / "verdicts.json").read_bytes()
    assert raw.startswith(b'{"verdicts":[{"id":"') and b"\n" not in raw, "the verdicts file is not compact JSON"
    assert "証明がありません".encode() in raw and ("😀" * 1_500).encode() in raw, "non-ASCII text should be UTF-8 as it is"
    assert b"\\ud83d" not in raw and b"\\u8a3c" not in raw, "non-ASCII text was escaped"
    tail = expect(by_name, "a log that is not ASCII", "not_proved", "exit code 1")["logTail"]
    assert tail == NOT_ASCII_LOG.decode(), f"a log that is not ASCII came back changed: {tail!r}"
    print(f"ok  the verdicts file is compact UTF-8 ({len(raw):,} bytes), and a log in other scripts comes back as it was")

    real = expect(by_name, "a real proof", "proved", "exactly the pinned statement")
    first = real["certFingerprint"]
    assert expect(by_name, "the same proof, run again", "proved", "exactly")["certFingerprint"] == first
    print("ok  the same proof has the same fingerprint, from another run at another path")
    assert real["logTail"] == proof["log"].decode(), "logTail is not the run's log"
    assert real["wallMs"] == 700, "wallMs is not the one in meta.json"
    expect(by_name, "return True", "not_proved", "no theorem named 'it_never_comes_back'")
    instead = expect(by_name, "another statement", "not_proved", "proves a different statement")["provedInstead"]
    assert instead == shown, f"provedInstead should be what the proof proves, got: {instead}"
    expect(by_name, "tampered proofs file", "not_proved", "the parts do not add up to the goal")
    expect(by_name, "proofs file not JSON", "not_proved", "could not be read: JSONDecodeError")
    expect(by_name, "proofs file over the cap", "not_proved", "too large")
    expect(by_name, "proofs file cut by the runner", "not_proved", "too large")
    expect(by_name, "no proofs file", "not_proved", "No proofs file")
    expect(by_name, "proofs file not in storage", "not_proved", "No proofs file")
    assert expect(by_name, "meta.json not in storage", "infra_error", "no meta.json")["wallMs"] is None
    expect(by_name, "no meta.json link", "infra_error", "no meta.json")
    assert expect(by_name, "infra set", "infra_error", "docker_error")["wallMs"] == 700
    assert expect(by_name, "meta.json of another answer", "infra_error", "meta.json")["wallMs"] is None
    never = expect(by_name, "the runner's setup failed", "infra_error", "docker_error")
    assert never["ran"] is False and never["wallMs"] == 0 and never["logTail"] == "", f"a setup failure: {never}"
    expect(by_name, "infra after it ran", "infra_error", "output_read_failed")
    expect(by_name, "infra after it started, no exit code", "infra_error", "output_read_failed")
    expect(by_name, "infra from a runner that does not say", "infra_error", "docker_error")
    expect(by_name, "a setup failure of another answer", "infra_error", "meta.json")
    marked = sorted(name for name, verdict in by_name.items() if "ran" in verdict)
    assert marked == ["the runner's setup failed"], f"ran: false belongs only to an answer that never started: {marked}"
    print("ok  ran: false only when this answer's own meta.json says started: false")
    expect(by_name, "sorry left in", "not_proved", "exit code 1")
    expect(by_name, "source refused", "not_proved", "source review refused")
    assert "not finished" in by_name["sorry left in"]["logTail"], "the log tail should say what failed"
    tail = expect(by_name, "timed out", "not_proved", "ran out of time")["logTail"]
    assert tail == long_log.decode()[-3_000:] and marker not in tail, "logTail is not the last 3000 characters"
    tail = expect(by_name, "out of memory", "not_proved", "ran out of memory")["logTail"]
    assert tail == "😀" * 1_500, "logTail must be cut to 3000 UTF-16 code units, as the API counts"
    expect(by_name, "slow to check", "not_proved", "went over its limits")
    assert seconds < 90, f"the batch took {seconds:.0f} s: the slow answer was not stopped in time"
    print(f"ok  the slow answer was stopped, and the batch of {len(batch.answers)} took {seconds:.0f} s")
    assert expect(by_name, "storage fails once", "proved", "exactly")["certFingerprint"] == first
    assert Storage.asked.count(batch.path("storage fails once", "meta")) == 2, "a 503 should be tried again"
    expect(by_name, "storage refuses", "infra_error", "could not download")
    assert Storage.asked.count(batch.path("storage refuses", "proofs")) == 1, "a 403 should not be tried again"
    joined_print = expect(by_name, "joined", "proved", "exactly")["certFingerprint"]
    assert expect(by_name, "joined, behind another theorem", "proved", "exactly")["certFingerprint"] == joined_print
    assert joined_print != first
    print("ok  a theorem that uses others keeps its fingerprint when another theorem comes first")
    expect(by_name, "the real proof of a theorem about numbers", "proved", "exactly")
    for name in ("wallMs below zero", "wallMs over a day"):
        assert expect(by_name, name, "proved", "exactly")["wallMs"] is None, f"{name}: wallMs should be null"

    for name, ours in (
        ("a forgery that prints as the pinned statement", "not plain text"),
        ("a name with >", "not plain text"),
        ("a name that prints like another", "not plain text"),
        ("two unknowns with one name", "same name"),
        ("a name with a prime", "not plain text"),
        ("a name of 41 characters", "not plain text"),
        ("an empty joined statement", "concludes nothing"),
        ("a statement about numbers with no conclusion", "concludes nothing"),
    ):
        expect_refused(by_name, name, crafted[name], ours)
    assert "same name" in by_name["two unknowns with one name"]["reason"]

    # The job's log is public: only counts and short lines, never a URL, a log or a proof.
    lines = run.stdout.splitlines()
    allowed = (r"Judging \d+ answers with totum [0-9a-f]{12}\.|[0-9a-f]{8} (proved|not_proved|infra_error)"
               r"|\d+ verdicts: proved \d+, not_proved \d+, infra_error \d+\.")
    assert all(re.fullmatch(allowed, line) for line in lines), f"the judge printed something else:\n{run.stdout}"
    assert len(lines) == len(batch.answers) + 2 and not run.stderr, f"the judge printed too much:\n{run.stdout}{run.stderr}"
    assert lines[0] == f"Judging {len(batch.answers)} answers with totum {INSTALLED[:12]}.", lines[0]
    print("ok  the judge prints only counts and one short line per answer")

    # A child that takes too long on the wall clock is stopped too.
    slow_file = tmp / "slow.json"
    slow_file.write_bytes(edited(proof["proofs"], slow))
    batch_judge.CHECK_WALL_SECONDS, started = 2, time.monotonic()
    assert batch_judge.check_isolated(slow_file, THEOREM) is None, "a child over the wall clock was not stopped"
    assert time.monotonic() - started < 10
    print("ok  a check over the wall clock is stopped")

    run, verdicts = judge(tmp, inputs([]))
    assert run.returncode == 0 and verdicts == {"verdicts": []}, f"an empty batch: {run.returncode} {verdicts}"
    print("ok  an empty batch has no verdicts")
    run, verdicts = judge(tmp, None, raw="{not json")
    assert run.returncode == 2 and verdicts is None, "inputs that are not JSON should stop the judge"
    no_statement = dict(batch.answers[0], statement="  \n")
    run, verdicts = judge(tmp, inputs([no_statement]))
    assert run.returncode == 2 and verdicts is None, "an answer with no pinned statement should stop the judge"
    run, verdicts = judge(tmp, inputs([dict(batch.answers[0], id="ab\ud800")]))
    assert run.returncode == 2 and verdicts is None, "an id that cannot be written as UTF-8 should stop the judge"
    print("ok  inputs that cannot be read stop the judge, with no verdicts file")

    # Judge with the totum the answers ran with, or not at all: exit 3, no verdicts file, one line on stderr.
    other = "0" * 40 if INSTALLED != "0" * 40 else "1" * 40
    missing = inputs(batch.answers[:1])
    del missing["totum"]
    for case, given, says in (
        ("name no totum", missing, "do not name the totum"),
        ("name a null totum", inputs(batch.answers[:1], totum=None), "do not name the totum"),
        ("name another commit", inputs(batch.answers[:1], totum=TOTUM.replace(INSTALLED, other)),
         f"ran with totum {other}, but {INSTALLED} is installed"),
        ("name a branch", inputs(batch.answers[:1], totum=TOTUM.replace(INSTALLED, "main")), "do not name"),
        ("name another repository", inputs(batch.answers[:1], totum=TOTUM.replace("tinyhumansai", "someone")),
         "do not name"),
        ("name a commit with a line break after it", inputs(batch.answers[:1], totum=TOTUM + "\n"), "do not name"),
    ):
        run, verdicts = judge(tmp, given)
        assert run.returncode == 3 and verdicts is None, f"inputs that {case}: exit {run.returncode}, {verdicts}"
        assert not run.stdout and len(run.stderr.splitlines()) == 1 and says in run.stderr, f"{case}: {run.stderr!r}"
    assert batch_judge.installed_totum() == INSTALLED, "the judge reads another commit than pip recorded"
    assert batch_judge.wrong_totum(TOTUM, INSTALLED) is None
    other_repo = TOTUM.replace("/totum@", "/somebody-else@")
    assert batch_judge.wrong_totum(other_repo, INSTALLED), "a spec from another repository should be refused"
    assert "recorded no commit" in batch_judge.wrong_totum(TOTUM, None), "a totum with no commit should be refused"
    print("ok  the judge refuses inputs that name no totum, or another one than is installed, and writes no verdicts")

    # A batch claimed before the pin moved to 3ae335d names 50ac9f0. This totum does not judge it: exit 3,
    # no verdicts. The server takes its answers back after the deadline.
    for old in (OLD_PIN_SPEC,):
        run, verdicts = judge(tmp, inputs(batch.answers[:1], totum=old))
        assert run.returncode == 3 and verdicts is None, f"a batch at the old pin was judged: exit {run.returncode}"
        assert f"ran with totum {OLD_PIN}, but {INSTALLED} is installed" in run.stderr, run.stderr
    # judge.yml installs the totum the batch names, so for that batch the judge has the old package, chemlean,
    # and no `totum`. It must say so and judge nothing, not fail on an import.
    inputs_file, out = tmp / "inputs.json", tmp / "verdicts.json"
    inputs_file.write_text(json.dumps(inputs(batch.answers[:1], totum=OLD_PIN_SPEC)), encoding="utf-8")
    out.unlink(missing_ok=True)
    without = ("import runpy, sys; sys.modules['totum'] = None; sys.argv = sys.argv[1:]; "
               "sys.path.insert(0, sys.argv[0].rsplit('/', 1)[0]); runpy.run_path(sys.argv[0], run_name='__main__')")
    run = subprocess.run(
        [sys.executable, "-c", without, str(HERE / "batch_judge.py"), "--inputs", str(inputs_file), "--out", str(out)],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert run.returncode == 3 and not out.exists(), f"a judge with no totum package: exit {run.returncode}, {run.stderr}"
    assert "no package `totum`" in run.stderr and "Nothing was judged" in run.stderr, run.stderr
    print("ok  a batch claimed at the old pin (50ac9f0, package chemlean) is not judged: exit 3, no verdicts")


if __name__ == "__main__":
    main()
