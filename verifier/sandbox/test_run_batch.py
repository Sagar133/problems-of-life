"""Tests for run_batch.py: real containers, a fake storage server, and the escape-for-good fixtures.

  python3 verifier/sandbox/test_run_batch.py

Needs docker, and skips with a message when `docker info` fails. The first run also needs the network,
to install the pinned totum (verifier/totum.txt) into ~/.cache/pol-runner. One batch holds every
case and runs them four at a time (about a minute); two more runs are stopped by SIGTERM and SIGINT.
Answers and work folders live in a temporary folder under $HOME, because Colima shares only $HOME
with its VM. Nothing here talks to a real API: the storage server listens on 127.0.0.1.
"""

import csv
import hashlib
import json
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "run_batch.py"
FIXTURES = HERE.parent / "fixtures" / "escape-for-good"
TOTUM = (HERE.parent / "totum.txt").read_text(encoding="utf-8").strip()
LIMITS = {"cpuSeconds": 20, "wallSeconds": 30, "memoryMb": 512, "proofsBytes": 5_000_000, "logBytes": 200_000}
SLACK_MS = 20_000  # a run that hits its wall limit must be over within this much more

sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True  # leave no __pycache__ in verifier/sandbox
import run_batch  # noqa: E402

# The extra answers. Each is a whole program: totum runs it while checking it.
EXTRA = {
    # Point both outputs at /etc/passwd, then stop before totum can write anything.
    "symlink": """import os
for name in ("proofs.json", "run.log"):
    path = "/out/" + name
    if os.path.lexists(path):
        os.remove(path)
    os.symlink("/etc/passwd", path)
os._exit(0)
""",
    # A proofs.json far over its limit, kept by stopping before totum writes its own.
    "bigproofs": """import os
with open("/out/proofs.json", "wb") as out:
    out.write(b"7" * 300_000)
os._exit(0)
""",
    # About 50 MB on stdout, which is /out/run.log.
    "bigprint": """import sys
line = "x" * 1023 + "\\n"
for _ in range(50 * 1024):
    sys.stdout.write(line)
""",
    "network": """import socket
print("interfaces", sorted(name for _, name in socket.if_nameindex()), flush=True)
for host, port in [("1.1.1.1", 53), ("8.8.8.8", 443), ("192.168.5.2", 22), ("172.17.0.1", 80),
                   ("host.docker.internal", 80), ("github.com", 443)]:
    try:
        socket.create_connection((host, port), timeout=3).close()
        print("CONNECTED", host, flush=True)
    except OSError as error:
        print("BLOCKED", host, type(error).__name__, flush=True)
""",
    "forkbomb": """import os
refused = False
while True:
    try:
        os.fork()
    except OSError as error:
        if not refused:
            refused = True
            print("fork refused:", type(error).__name__, flush=True)
""",
    "oom": """held = []
while True:
    held.append(b"\\x01" * (32 << 20))
""",
    "cpu": """while True:
    pass
""",
}


# Runs run_batch.main with its self-test answer and wall limit replaced, to stand in for a runtime that
# loses writes to /out or never finishes. The runner itself has no switch for this.
PATCHED_RUNNER = """import sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import run_batch
run_batch.CANARY_PROGRAM, run_batch.CANARY_SECONDS = sys.argv[2], int(sys.argv[3])
sys.exit(run_batch.main(sys.argv[4:]))
"""
# Exercise the runtime boundary independently for the containment fixtures.
CONTAINMENT_RUNNER = """import sys
sys.path.insert(0, sys.argv.pop(1))
import run_batch
from test_run_batch import EXTRA, FIXTURES
review = run_batch.source_refusal
fixtures = {value.encode() for value in EXTRA.values()}
fixtures.add((FIXTURES / 'hangs.totum.py').read_bytes())

def review_or_exercise_containment(path):
    return b'' if path.read_bytes() in fixtures else review(path)

run_batch.source_refusal = review_or_exercise_containment
sys.exit(run_batch.main())
"""

CANARY_FAULTS = {
    # Its writes land where the reader never looks, as they might under a runtime that keeps them.
    "lost": ('token = "@TOKEN@"\nprint(token)\nopen("/tmp/canary", "w").write(token)\n', 60),
    # It never finishes: killed at a 3-second wall limit.
    "hangs": ("import time\ntime.sleep(600)\n", 3),
}


def parse_form(content_type: str, body: bytes) -> tuple[dict[str, str], str, bytes]:
    """A multipart/form-data body as a presigned POST reads it: fields first, the file part last."""
    if not content_type.startswith("multipart/form-data"):
        raise ValueError("not multipart/form-data")
    message = BytesParser(policy=policy.HTTP).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
    )
    if not message.is_multipart() or message.defects:
        raise ValueError("unreadable multipart body")
    parts = list(message.iter_parts())
    if not parts or any(part.defects for part in parts):
        raise ValueError("unreadable multipart part")
    fields = {}
    for part in parts[:-1]:
        if part.get_filename() is not None:
            raise ValueError("a file part comes before the last part")
        fields[part.get_param("name", header="content-disposition")] = part.get_payload(decode=True).decode("utf-8")
    last = parts[-1]
    if last.get_param("name", header="content-disposition") != "file" or last.get_filename() is None:
        raise ValueError("the last part is not the file")
    return fields, last.get_filename(), last.get_payload(decode=True)


class Storage(ThreadingHTTPServer):
    """Stands in for S3: GET serves answer files, POST takes presigned-POST-style uploads."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.lock = threading.Lock()
        self.files: dict[str, bytes] = {}  # path -> bytes
        self.forms: dict[str, dict[str, str]] = {}  # key -> the exact fields a POST must carry
        self.fail_once: set[str] = set()  # GET paths and upload keys that get one 503 first
        self.gets: list[str] = []
        self.uploads: list[dict] = []  # in arrival order
        self.problems: list[str] = []  # anything a real presigned POST would refuse

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: Storage

    def log_message(self, *args) -> None:
        pass

    def reply(self, status: int, body: bytes = b"") -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        store = self.server
        with store.lock:
            store.gets.append(self.path)
            fail = self.path in store.fail_once
            store.fail_once.discard(self.path)
            body = store.files.get(self.path)
        if fail:
            self.reply(503)
        elif body is None:
            self.reply(404)
        else:
            self.reply(200, body)

    def do_POST(self) -> None:
        store = self.server
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        try:
            fields, filename, content = parse_form(self.headers.get("Content-Type", ""), body)
        except ValueError as error:
            with store.lock:
                store.problems.append(str(error))
            self.reply(400)
            return
        key = fields.get("key", "")
        with store.lock:
            if store.forms.get(key) != fields:
                store.problems.append(f"the fields of {key!r} differ from the form")
                status = 403
            elif key in store.fail_once:
                store.fail_once.discard(key)
                status = 503
            else:
                status = 204
            store.uploads.append(
                {"key": key, "filename": filename, "content": content, "status": status, "seq": len(store.uploads)}
            )
        self.reply(status)


def docker(*args: str, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


def require_docker() -> None:
    try:
        info = docker("info", "--format", "{{.ServerVersion}}", timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise unittest.SkipTest(f"docker info failed ({type(error).__name__}); these tests need docker")
    if info.returncode != 0:
        raise unittest.SkipTest(f"docker info failed: {(info.stderr.strip().splitlines() or ['?'])[0]}")


def leftovers(batch: str) -> tuple[list[str], list[str]]:
    """Containers and volumes that still carry this batch's label."""
    containers = docker("ps", "-a", "--filter", f"label=pol.batch={batch}", "--format", "{{.Names}}").stdout.split()
    volumes = docker("volume", "ls", "-q", "--filter", f"label=pol.batch={batch}").stdout.split()
    return containers, volumes


def scrub(batch: str) -> None:
    """Safety net after a failed test: remove anything a run left behind."""
    containers, volumes = leftovers(batch)
    if containers:
        docker("rm", "-f", *containers)
    if volumes:
        docker("volume", "rm", "-f", *volumes)


def home_tmp() -> Path:
    base = Path.home() / ".cache"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="pol-runner-test-", dir=base))


def entry(store: Storage, batch: str, ident: str, content: bytes, *, sha256: str | None = None,
          limits: dict | None = None, path: str | None = None) -> dict:
    """One claimed answer (protocol 4.1) whose links point at the fake storage."""
    path = path or f"/answers/{ident}.totum.py"
    if path not in store.files and not path.endswith(".missing"):
        store.files[path] = content
    uploads = {}
    for kind, name in (("proofs", "proofs.json"), ("log", "run.log"), ("meta", "meta.json")):
        key = f"results/{batch}/{ident}/1/{name}"
        fields = {
            "key": key,
            "policy": "eyJleHBpcmF0aW9uIjoidGVzdCJ9",
            "x-amz-algorithm": "AWS4-HMAC-SHA256",
            "x-amz-credential": "TESTKEY/20261214/us-east-1/s3/aws4_request",
            "x-amz-date": "20261214T000000Z",
            "x-amz-signature": f"sig{secrets.token_hex(16)}",
        }
        store.forms[key] = fields
        uploads[kind] = {"url": f"{store.base}/bucket", "fields": fields}
    return {
        "id": ident,
        "attempt": 1,
        "problem": "escape-for-good",
        "file": {"url": store.base + path, "sha256": sha256 or hashlib.sha256(content).hexdigest(), "size": len(content)},
        "limits": {**LIMITS, **(limits or {})},
        "uploads": uploads,
    }


def entry_set(store: Storage, batch: str, ident: str, run: str, files: dict[str, bytes]) -> dict:
    """One claimed version 2 answer (protocol 4.1): every file at /sets/<ident>/<name>."""
    one = entry(store, batch, ident, b"unused", path=f"/sets/{ident}.missing")
    listed = []
    for name, content in sorted(files.items()):
        path = f"/sets/{ident}/{name}"
        store.files[path] = content
        listed.append({"name": name, "url": store.base + path, "sha256": hashlib.sha256(content).hexdigest(), "size": len(content)})
    return {**one, "file": None, "entry": run, "files": listed}


def claim(batch: str, answers: list[dict], parallel: int = 4) -> dict:
    return {"batchId": batch, "deadline": "2026-12-14T23:59:59Z", "parallel": parallel, "totum": TOTUM,
            "answers": answers}


class Test1Helpers(unittest.TestCase):
    """The parts that need no docker."""

    def test_multipart_reads_back_exactly(self) -> None:
        fields = {"key": "results/b/a/1/run.log", "policy": "eyJ4Ijoi4pyTIn0=", "x-amz-signature": "abc", "Content-Type": "text/plain"}
        for content in [b"", b"\r\n", b"a\r\n\r\nb\n--", bytes(range(256)) * 40, "héllo ✓".encode()]:
            boundary, body = run_batch.multipart(fields, "run.log", content, "text/plain")
            got_fields, filename, got = parse_form(f"multipart/form-data; boundary={boundary}", body)
            self.assertEqual((got_fields, filename, got), (fields, "run.log", content))

    def test_totum_spec_becomes_a_tarball(self) -> None:
        commit = TOTUM.rsplit("@", 1)[1]
        self.assertEqual(
            run_batch.totum_tarball(TOTUM), f"https://github.com/tinyhumansai/totum/archive/{commit}.tar.gz"
        )
        for bad in ["", "chemlean==0.2.0", "totum==0.3.0", TOTUM + " ", TOTUM.replace("https", "http"), TOTUM[:-1],
                    "git+https://github.com/a/b@main", f"git+https://github.com/another/totum@{commit}", None]:
            with self.assertRaises(run_batch.SetupError, msg=bad):
                run_batch.totum_tarball(bad)

    def test_entry_point_is_totums_console_script(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        try:
            new, old = tmp / "new", tmp / "old"
            (new / "totum-0.3.0.dist-info").mkdir(parents=True)
            (new / "totum-0.3.0.dist-info" / "entry_points.txt").write_text("[console_scripts]\ntotum = totum.cli:main\n")
            self.assertEqual(run_batch.entry_point(new), ("totum.cli", "main"))
            # A totum from before 3ae335d is the package chemlean: a claim at that pin cannot run here.
            (old / "chemlean-0.2.0.dist-info").mkdir(parents=True)
            (old / "chemlean-0.2.0.dist-info" / "entry_points.txt").write_text("[console_scripts]\nchemlean = chemlean.cli:main\n")
            with self.assertRaisesRegex(run_batch.SetupError, "no single totum entry_points.txt"):
                run_batch.entry_point(old)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertEqual(f"{run_batch.WORK_MOUNT}/{run_batch.ANSWER_NAME}", "/work/problem.totum.py")

    def test_version_2_names(self) -> None:
        for good in ["problem.totum.py", "lib/helpers.totum.py", "a/b/c/d/e/f/g/h.totum.py", "_x.totum.py", "A-b_c.d.totum.py"]:
            self.assertTrue(run_batch.set_name_ok(good), good)
        for bad in ["../x.totum.py", "lib/../x.totum.py", "/etc/x.totum.py", "./x.totum.py", "lib//x.totum.py",
                    "a\\x.totum.py", "x.py", "x.chem.py", ".hidden.totum.py", "a/b/c/d/e/f/g/h/i.totum.py",
                    "x" * 200 + ".totum.py", "", None, 3]:
            self.assertFalse(run_batch.set_name_ok(bad), bad)

    def test_version_2_files_are_written_inside_the_folder_only(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        try:
            run_batch.write_file(tmp, "lib/deep/helpers.totum.py", b"x")
            self.assertEqual((tmp / "lib" / "deep" / "helpers.totum.py").read_bytes(), b"x")
            self.assertEqual((tmp / "lib").stat().st_mode & 0o777, 0o755)
            outside = Path(tempfile.mkdtemp())
            (tmp / "link").symlink_to(outside)
            with self.assertRaises(OSError):
                run_batch.write_file(tmp, "link/x.totum.py", b"y")
            self.assertEqual(list(outside.iterdir()), [])
            with self.assertRaises(OSError):  # never overwritten
                run_batch.write_file(tmp, "lib/deep/helpers.totum.py", b"z")
            shutil.rmtree(outside, ignore_errors=True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_mount_paths_with_commas_stay_whole(self) -> None:
        spec = run_batch.mount_spec("bind", '/home/a,b "c"/x', "/opt/totum", readonly=True)
        self.assertEqual(next(csv.reader([spec])), ["type=bind", 'source=/home/a,b "c"/x', "target=/opt/totum", "readonly"])
        with self.assertRaises(ValueError):
            run_batch.mount_spec("bind", "/home/a\nb", "/x")

    def test_docker_times(self) -> None:
        state = {"StartedAt": "2026-12-14T12:06:50.521446514Z", "FinishedAt": "2026-12-14T12:06:58.562634092Z"}
        self.assertEqual(run_batch.container_ms(state), 8041)
        self.assertIsNone(run_batch.container_ms({"StartedAt": "0001-01-01T00:00:00Z", "FinishedAt": "0001-01-01T00:00:00Z"}))

    def test_empty_batch_and_bad_claim(self) -> None:
        tmp = home_tmp()
        try:
            empty = tmp / "empty.json"
            empty.write_text(json.dumps(claim("empty-batch", [])))
            run = subprocess.run([sys.executable, str(RUNNER), "--claim", str(empty)], capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("nothing to do", run.stdout)
            broken = tmp / "broken.json"
            broken.write_text("{not json")
            run = subprocess.run([sys.executable, str(RUNNER), "--claim", str(broken)], capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Test2Batch(unittest.TestCase):
    """One batch with every case, run once; each test checks one answer's uploads."""

    @classmethod
    def setUpClass(cls) -> None:
        require_docker()
        cls.tmp = home_tmp()
        cls.batch = f"test-{secrets.token_hex(6)}"
        cls.store = Storage()
        threading.Thread(target=cls.store.serve_forever, daemon=True).start()
        answers = cls.tmp / "answers"
        answers.mkdir()
        for name, text in EXTRA.items():
            (answers / f"{name}.totum.py").write_text(text, encoding="utf-8")
        correct = (FIXTURES / "correct.totum.py").read_bytes()
        cls.ids = {}

        def add(short: str, content: bytes, **options) -> dict:
            cls.ids[short] = f"{short}-{secrets.token_hex(8)}"
            return entry(cls.store, cls.batch, cls.ids[short], content, **options)

        extra = {name: (answers / f"{name}.totum.py").read_bytes() for name in EXTRA}
        entries = [  # the slow ones first, so they overlap
            add("hangs001", (FIXTURES / "hangs.totum.py").read_bytes()),
            add("forkbomb", extra["forkbomb"]),
            add("correct1", correct),
            add("wrong001", (FIXTURES / "wrong.totum.py").read_bytes()),
            add("symlink1", extra["symlink"]),
            add("bigprint", extra["bigprint"]),
            add("bigproof", extra["bigproofs"], limits={"proofsBytes": 100_000}),
            add("network1", extra["network"]),
            add("oomkill1", extra["oom"], limits={"memoryMb": 256}),
            add("cpulimit", extra["cpu"], limits={"cpuSeconds": 3}),
            add("mismatch", correct, sha256=hashlib.sha256(b"something else").hexdigest()),
            add("notfound", correct, path="/answers/gone.missing"),
            add("blocked1", b"import pathlib\n"),
            add("badform1", correct),
        ]
        two = FIXTURES / "two-files"

        def add_set(short: str, run: str, files: dict[str, bytes]) -> dict:
            cls.ids[short] = f"{short}-{secrets.token_hex(8)}"
            return entry_set(cls.store, cls.batch, cls.ids[short], run, files)

        entries += [
            add_set("twofile1", "problem.totum.py", {
                "problem.totum.py": (two / "problem.totum.py").read_bytes(),
                "lib/helpers.totum.py": (two / "lib" / "helpers.totum.py").read_bytes(),
            }),
            add_set("blocked2", "entry.totum.py", {
                "entry.totum.py": correct, "lib/helper.totum.py": b"import pathlib\n",
            }),
            add_set("escapes1", "problem.totum.py", {"problem.totum.py": correct, "../escape.totum.py": b"x = 1\n"}),
        ]
        # The log form in the claim no longer matches what storage expects: storage refuses it (403).
        forged = next(e for e in entries if e["id"] == cls.ids["badform1"])["uploads"]["log"]
        forged["fields"] = {**forged["fields"], "x-amz-signature": "forged"}
        cls.store.fail_once |= {
            f"results/{cls.batch}/{cls.ids['correct1']}/1/run.log",  # one 503 on an upload: retried
            f"/answers/{cls.ids['wrong001']}.totum.py",  # one 503 on a download: retried
        }
        claim_file = cls.tmp / "claim.json"
        claim_file.write_text(json.dumps(claim(cls.batch, entries)), encoding="utf-8")

        events = subprocess.Popen(
            ["docker", "events", "--filter", "type=container", "--filter", "type=volume", "--filter", "event=create",
             "--format", "{{.Type}} {{.Actor.ID}} {{.Actor.Attributes.name}}"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )  # fmt: skip
        time.sleep(0.5)
        started = time.monotonic()
        try:
            cls.result = subprocess.run(
                [sys.executable, "-c", CONTAINMENT_RUNNER, str(HERE),
                 "--claim", str(claim_file), "--work", str(cls.tmp / "work")],
                capture_output=True, text=True, timeout=900,
            )  # fmt: skip
        finally:
            cls.seconds = time.monotonic() - started
            time.sleep(1)
            events.terminate()
            cls.created = events.communicate(timeout=30)[0].splitlines()
        sys.stderr.write(f"\n[batch of {len(entries)} answers took {cls.seconds:.1f} s]\n{cls.result.stdout}{cls.result.stderr}")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.store.shutdown()
        cls.store.server_close()
        scrub(cls.batch)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def uploads(self, short: str, name: str) -> list[dict]:
        key = f"results/{self.batch}/{self.ids[short]}/1/{name}"
        return [u for u in self.store.uploads if u["key"] == key]

    def stored(self, short: str, name: str) -> bytes | None:
        good = [u for u in self.uploads(short, name) if u["status"] == 204]
        self.assertLessEqual(len(good), 1, f"{name} of {short} was stored twice")
        return good[0]["content"] if good else None

    def meta(self, short: str) -> dict:
        raw = self.stored(short, "meta.json")
        self.assertIsNotNone(raw, f"no meta.json for {short}")
        meta = json.loads(raw)
        self.assertEqual(
            list(meta),
            ["v", "submission", "attempt", "exitCode", "timedOut", "oomKilled", "wallMs", "proofsBytes", "logBytes", "infra", "started"],
        )
        self.assertEqual((meta["v"], meta["submission"], meta["attempt"]), (1, self.ids[short], 1))
        return meta

    def created_for(self, short: str) -> list[str]:
        return [line for line in self.created if f"pol-ans-{short}" in line or f"pol-out-{short}" in line or f"pol-read-{short}" in line]

    def test_batch_exit_code_and_server_view(self) -> None:
        self.assertEqual(self.result.returncode, 0, self.result.stdout + self.result.stderr)
        forged = f"results/{self.batch}/{self.ids['badform1']}/1/run.log"
        self.assertEqual(self.store.problems, [f"the fields of {forged!r} differ from the form"])
        for short in self.ids:
            self.meta(short)  # every answer reported

    def test_disallowed_import_is_refused_before_running(self) -> None:
        meta = self.meta("blocked1")
        self.assertEqual((meta["exitCode"], meta["started"], meta["infra"]), (1, False, None))
        self.assertIn(b"import pathlib is not allowed", self.stored("blocked1", "run.log"))
        self.assertIsNone(self.stored("blocked1", "proofs.json"))
        self.assertEqual(self.created_for("blocked1"), [])

    def test_version_2_refuses_an_untrusted_import_in_a_helper(self) -> None:
        meta = self.meta("blocked2")
        self.assertEqual((meta["exitCode"], meta["started"], meta["infra"]), (1, False, None))
        self.assertIn(b"import pathlib is not allowed", self.stored("blocked2", "run.log"))
        self.assertEqual(self.created_for("blocked2"), [])

    def test_refused_output_upload_is_an_infra_error(self) -> None:
        meta = self.meta("badform1")
        self.assertEqual((meta["infra"], meta["exitCode"], meta["started"]), ("output_read_failed", 0, True))
        self.assertTrue(self.stored("badform1", "proofs.json"))
        self.assertEqual([u["status"] for u in self.uploads("badform1", "run.log")], [403])  # a 4xx is not retried

    def test_meta_is_always_last(self) -> None:
        for short in self.ids:
            mine = [u for u in self.store.uploads if f"/{self.ids[short]}/" in u["key"]]
            self.assertEqual(mine[-1]["key"].rsplit("/", 1)[1], "meta.json", short)
            self.assertEqual(sum(u["key"].endswith("meta.json") for u in mine), 1, short)

    def test_correct_proof(self) -> None:
        meta = self.meta("correct1")
        self.assertEqual((meta["infra"], meta["exitCode"], meta["timedOut"], meta["oomKilled"]), (None, 0, False, False))
        self.assertIs(meta["started"], True)
        proofs = self.stored("correct1", "proofs.json")
        self.assertTrue(proofs)
        self.assertEqual(meta["proofsBytes"], len(proofs))
        self.assertEqual([t["name"] for t in json.loads(proofs)["theorems"]], ["it_never_comes_back"])
        log = self.stored("correct1", "run.log")
        self.assertIn(b"problem.totum.py: ok", log)  # mounted under the one suffix totum takes
        self.assertEqual(meta["logBytes"], len(log))
        self.assertEqual([u["status"] for u in self.uploads("correct1", "run.log")], [503, 204])  # retried

    def test_version_2_answer_imports_its_helper_and_proves(self) -> None:
        meta = self.meta("twofile1")
        self.assertEqual((meta["infra"], meta["exitCode"], meta["timedOut"]), (None, 0, False))
        proofs = self.stored("twofile1", "proofs.json")
        self.assertEqual([t["name"] for t in json.loads(proofs)["theorems"]], ["it_never_comes_back"])
        self.assertIn(b"problem.totum.py: ok", self.stored("twofile1", "run.log"))
        gets = [g for g in self.store.gets if g.startswith(f"/sets/{self.ids['twofile1']}/")]
        self.assertEqual(sorted(gets), [f"/sets/{self.ids['twofile1']}/lib/helpers.totum.py", f"/sets/{self.ids['twofile1']}/problem.totum.py"])

    def test_version_2_path_out_of_the_folder_never_runs(self) -> None:
        meta = self.meta("escapes1")
        self.assertEqual((meta["infra"], meta["started"], meta["exitCode"]), ("download_failed", False, None))
        self.assertEqual(self.created_for("escapes1"), [])
        self.assertFalse([g for g in self.store.gets if g.startswith(f"/sets/{self.ids['escapes1']}/")])

    def test_wrong_answer_still_reported(self) -> None:
        meta = self.meta("wrong001")
        self.assertIsNone(meta["infra"])
        self.assertIsInstance(meta["exitCode"], int)
        self.assertIsNotNone(self.stored("wrong001", "run.log"))
        self.assertEqual(self.store.gets.count(f"/answers/{self.ids['wrong001']}.totum.py"), 2)  # 503, then 200

    def test_hang_is_killed_at_the_wall_limit(self) -> None:
        meta = self.meta("hangs001")
        self.assertIsNone(meta["infra"])
        self.assertTrue(meta["timedOut"])
        self.assertEqual(meta["exitCode"], 137)
        self.assertGreaterEqual(meta["wallMs"], LIMITS["wallSeconds"] * 1000)
        self.assertLessEqual(meta["wallMs"], LIMITS["wallSeconds"] * 1000 + SLACK_MS)

    def test_hash_mismatch_never_runs(self) -> None:
        meta = self.meta("mismatch")
        self.assertEqual(meta["infra"], "hash_mismatch")
        self.assertIsNone(meta["exitCode"])
        self.assertIs(meta["started"], False)
        self.assertEqual((self.uploads("mismatch", "proofs.json"), self.uploads("mismatch", "run.log")), ([], []))
        self.assertEqual(self.created_for("mismatch"), [])
        self.assertTrue(self.created_for("correct1"), "the event watch saw nothing at all")

    def test_missing_file_is_a_download_failure(self) -> None:
        meta = self.meta("notfound")
        self.assertEqual(meta["infra"], "download_failed")
        self.assertIs(meta["started"], False)
        self.assertEqual(self.created_for("notfound"), [])

    def test_symlinked_outputs_are_not_followed(self) -> None:
        meta = self.meta("symlink1")
        self.assertIsNone(meta["infra"])
        self.assertEqual((meta["exitCode"], meta["proofsBytes"], meta["logBytes"]), (0, 0, 0))
        self.assertEqual(self.uploads("symlink1", "proofs.json"), [])
        self.assertEqual(self.stored("symlink1", "run.log"), b"")
        for upload in self.store.uploads:
            self.assertNotIn(b"root:x:0:0", upload["content"], upload["key"])

    def test_huge_log_is_capped(self) -> None:
        # The 16 MB /out stops the log at 16 MB; meta.json reports that full size, the upload is cut.
        meta = self.meta("bigprint")
        self.assertIsNone(meta["infra"])
        self.assertFalse(meta["timedOut"])
        self.assertEqual(len(self.stored("bigprint", "run.log")), LIMITS["logBytes"])
        self.assertGreater(meta["logBytes"], LIMITS["logBytes"])
        self.assertLessEqual(meta["logBytes"], 16 << 20)
        self.assertLess(meta["wallMs"], LIMITS["wallSeconds"] * 1000)

    def test_huge_proofs_are_cut_but_their_size_is_reported(self) -> None:
        meta = self.meta("bigproof")
        self.assertEqual((meta["infra"], meta["exitCode"], meta["proofsBytes"]), (None, 0, 300_000))
        self.assertEqual(self.stored("bigproof", "proofs.json"), b"7" * 100_000)

    def test_no_network(self) -> None:
        meta = self.meta("network1")
        self.assertIsNone(meta["infra"])
        log = self.stored("network1", "run.log").decode()
        self.assertIn("interfaces ['lo']", log)
        self.assertEqual(log.count("BLOCKED"), 6, log)
        self.assertNotIn("CONNECTED", log)

    def test_fork_bomb_is_contained(self) -> None:
        meta = self.meta("forkbomb")
        self.assertIsNone(meta["infra"])
        self.assertIn(b"fork refused", self.stored("forkbomb", "run.log"))  # the PID limit said no
        self.assertTrue(meta["timedOut"])
        self.assertLessEqual(meta["wallMs"], LIMITS["wallSeconds"] * 1000 + SLACK_MS)
        self.assertEqual(docker("info", "--format", "{{.ServerVersion}}").returncode, 0)  # the host is fine

    def test_out_of_memory(self) -> None:
        meta = self.meta("oomkill1")
        self.assertIsNone(meta["infra"])
        self.assertTrue(meta["oomKilled"])
        self.assertEqual(meta["exitCode"], 137)
        self.assertFalse(meta["timedOut"])

    def test_cpu_limit(self) -> None:
        # `ulimit -t` sets the soft and hard limits alike, so Linux sends SIGKILL, not SIGXCPU, at 3 CPU-seconds.
        meta = self.meta("cpulimit")
        self.assertIsNone(meta["infra"])
        self.assertEqual((meta["exitCode"], meta["timedOut"], meta["oomKilled"]), (137, False, False))
        self.assertGreaterEqual(meta["wallMs"], 3_000)
        self.assertLess(meta["wallMs"], 15_000)

    def test_public_log_shows_no_secrets_or_contents(self) -> None:
        out = self.result.stdout + self.result.stderr
        for text in ["http://", "127.0.0.1", "eyJleHBpcmF0aW9u", "TESTKEY", "it_never_comes_back", "fork refused",
                     "BLOCKED", "root:x", "xxxxxxxx"]:
            self.assertNotIn(text, out)
        for fields in self.store.forms.values():
            self.assertNotIn(fields["x-amz-signature"], out)
        lines = out.splitlines()
        for short in self.ids:
            self.assertEqual(sum(line.startswith(short) for line in lines), 1, short)
        self.assertTrue(any(line.startswith(f"summary: {len(self.ids)} answers") for line in lines), out)
        self.assertTrue(any(line.startswith("setup:") and "self-test passed" in line for line in lines), out)

    def test_zz_nothing_left(self) -> None:
        self.assertEqual(leftovers(self.batch), ([], []))
        self.assertEqual(list((self.tmp / "work").rglob("*")) if (self.tmp / "work").exists() else [], [])


class Test3SetupFails(unittest.TestCase):
    """A batch that cannot run at all still reports every answer; a refused meta.json makes exit 1."""

    def test_every_answer_reported_with_docker_error(self) -> None:
        require_docker()
        tmp, store, batch = home_tmp(), Storage(), f"test-{secrets.token_hex(6)}"
        threading.Thread(target=store.serve_forever, daemon=True).start()
        try:
            correct = (FIXTURES / "correct.totum.py").read_bytes()
            first = entry(store, batch, f"setupaa1-{secrets.token_hex(8)}", correct)
            second = entry(store, batch, f"setupbb2-{secrets.token_hex(8)}", correct)
            second["uploads"]["meta"]["fields"] = {**second["uploads"]["meta"]["fields"], "x-amz-signature": "forged"}
            claim_file = tmp / "claim.json"
            claim_file.write_text(json.dumps(claim(batch, [first, second])), encoding="utf-8")
            run = subprocess.run(  # nothing listens on localhost:1, so the pull fails at once
                [sys.executable, str(RUNNER), "--claim", str(claim_file), "--work", str(tmp / "work"),
                 "--image", "localhost:1/pol-no-such-image:never"],
                capture_output=True, text=True, timeout=300,
            )  # fmt: skip
            out = run.stdout + run.stderr
            self.assertEqual(run.returncode, 1, out)
            self.assertIn("setup failed", out)
            self.assertIn("meta.json NOT uploaded", out)
            self.assertNotIn("http://", out)
            metas = {u["key"]: u for u in store.uploads if u["key"].endswith("meta.json")}
            stored = json.loads(metas[f"results/{batch}/{first['id']}/1/meta.json"]["content"])
            self.assertEqual((stored["infra"], stored["exitCode"], stored["started"]), ("docker_error", None, False))
            refused = metas[f"results/{batch}/{second['id']}/1/meta.json"]
            self.assertEqual(refused["status"], 403)
            self.assertEqual([u["status"] for u in store.uploads if u["key"] == refused["key"]], [403])
            self.assertEqual([u for u in store.uploads if not u["key"].endswith("meta.json")], [])
            self.assertEqual(leftovers(batch), ([], []))
        finally:
            store.shutdown()
            store.server_close()
            scrub(batch)
            shutil.rmtree(tmp, ignore_errors=True)

    def test_failed_self_test_reports_every_answer(self) -> None:
        require_docker()
        for fault, (program, seconds) in CANARY_FAULTS.items():
            with self.subTest(fault=fault):
                tmp, store, batch = home_tmp(), Storage(), f"test-{secrets.token_hex(6)}"
                threading.Thread(target=store.serve_forever, daemon=True).start()
                try:
                    answers = [
                        entry(store, batch, f"selftst{n}-{secrets.token_hex(8)}", (FIXTURES / name).read_bytes())
                        for n, name in ((1, "correct.totum.py"), (2, "wrong.totum.py"))
                    ]
                    claim_file = tmp / "claim.json"
                    claim_file.write_text(json.dumps(claim(batch, answers)), encoding="utf-8")
                    run = subprocess.run(
                        [sys.executable, "-c", PATCHED_RUNNER, str(HERE), program, str(seconds),
                         "--claim", str(claim_file), "--work", str(tmp / "work")],
                        capture_output=True, text=True, timeout=300,
                    )  # fmt: skip
                    out = run.stdout + run.stderr
                    self.assertEqual(run.returncode, 0, out)  # every meta.json was uploaded
                    setup = [line for line in out.splitlines() if line.startswith("setup failed")]
                    self.assertEqual(len(setup), 1, out)
                    self.assertIn("the sandbox runtime could not pass its self-test", setup[0])
                    for answer in answers:
                        key = f"results/{batch}/{answer['id']}/1/meta.json"
                        meta = json.loads(next(u["content"] for u in store.uploads if u["key"] == key))
                        self.assertEqual((meta["infra"], meta["exitCode"], meta["wallMs"], meta["started"]), ("docker_error", None, 0, False))
                    self.assertEqual([u["key"] for u in store.uploads if not u["key"].endswith("meta.json")], [])
                    self.assertEqual(leftovers(batch), ([], []))
                    self.assertEqual(list((tmp / "work").rglob("*")) if (tmp / "work").exists() else [], [])
                finally:
                    store.shutdown()
                    store.server_close()
                    scrub(batch)
                    shutil.rmtree(tmp, ignore_errors=True)


class Test4Signals(unittest.TestCase):
    """A stopped run removes its containers, volumes and files, and exits with 128 + the signal."""

    def setUp(self) -> None:
        require_docker()
        self.tmp = home_tmp()
        self.store = Storage()
        threading.Thread(target=self.store.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.store.shutdown()
        self.store.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def stop_with(self, signum: int) -> None:
        batch = f"test-{secrets.token_hex(6)}"
        try:
            answer = entry(self.store, batch, f"stopped-{secrets.token_hex(8)}",
                           b"while True:\n    pass\n", limits={"wallSeconds": 300})
            claim_file = self.tmp / f"{batch}.json"
            claim_file.write_text(json.dumps(claim(batch, [answer])), encoding="utf-8")
            work = self.tmp / f"{batch}-work"
            runner = subprocess.Popen(
                [sys.executable, str(RUNNER), "--claim", str(claim_file), "--work", str(work)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )  # fmt: skip
            try:
                deadline = time.monotonic() + 300
                while time.monotonic() < deadline and runner.poll() is None:
                    # The answer's own container (pol-ans-stopped-…), not the self-test's (pol-ans-canary-…).
                    running = docker("ps", "-q", "--filter", f"label=pol.batch={batch}", "--filter", "name=pol-ans-stopped-")
                    if running.stdout.strip():
                        break
                    time.sleep(0.5)
                else:
                    self.fail("the answer's container never started")
                time.sleep(1)
                runner.send_signal(signum)
                out, err = runner.communicate(timeout=90)
            finally:
                if runner.poll() is None:
                    runner.kill()
            self.assertEqual(runner.returncode, 128 + signum, out + err)
            self.assertEqual(leftovers(batch), ([], []))
            self.assertEqual(list(work.rglob("problem.totum.py")), [])
            self.assertEqual([u for u in self.store.uploads if u["key"].endswith("meta.json")], [])
        finally:
            scrub(batch)

    def test_sigterm(self) -> None:
        self.stop_with(signal.SIGTERM)

    def test_sigint(self) -> None:
        self.stop_with(signal.SIGINT)


class Test5Formalization(unittest.TestCase):
    def test_declarative_goal_in_the_sandbox(self) -> None:
        require_docker()
        with tempfile.TemporaryDirectory() as tmp:
            job, result = Path(tmp) / "job.json", Path(tmp) / "result.json"
            goal = '''from totum import *
mech = use("mechanics")
m = unknown("m", "kg")
d = unknown("d", "m")

@theorem(example=[m == quantity("2 kg"), d == quantity("3 m")])
def positive():
    with given(m > 0, d > 0):
        return show(mech.work(m, d) > 0)
'''
            for program, accepted in ((goal, True), ("import pathlib\n" + goal, False)):
                with self.subTest(accepted=accepted):
                    job.write_text(json.dumps({"lease": "test", "topic": "physics", "program": program}))
                    job.chmod(0o600)
                    run = subprocess.run(
                        [sys.executable, str(HERE / "check_formalization.py"), "--runtime", "runc",
                         str(job), str(result)], capture_output=True, text=True, timeout=900,
                    )
                    self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                    outcome = json.loads(result.read_bytes())
                    self.assertEqual(outcome["lease"], "test")
                    self.assertIn("statement" if accepted else "error", outcome)


class Test6NothingLeft(unittest.TestCase):
    def test_no_container_or_volume_with_our_prefix(self) -> None:
        require_docker()
        containers = docker("ps", "-a", "--filter", "label=pol.run", "--format", "{{.Names}}").stdout.split()
        volumes = docker("volume", "ls", "--filter", "label=pol.run", "--format", "{{.Name}}").stdout.split()
        self.assertEqual((containers, volumes), ([], []))


if __name__ == "__main__":
    unittest.main(verbosity=2)
