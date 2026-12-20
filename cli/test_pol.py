"""Tests for cli/pol.py. No network: a fake API runs on 127.0.0.1, and every test has its own config folder.

    python3 cli/test_pol.py

Signing tests need ssh-keygen. The check tests run real totum only when a Python that can import
totum is found (POL_TEST_PYTHON, this Python, or ~/.venvs/pol-cli-test/bin/python); otherwise
they are skipped.
"""

from __future__ import annotations

import ast
import contextlib
import email.utils
import hashlib
import io
import json
import os
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
import pol  # noqa: E402

PROBLEM_ID = "escape-for-good"
PROBLEM_DIR = REPO / "verifier" / "fixtures" / "problems" / PROBLEM_ID
FIXTURES = REPO / "verifier" / "fixtures" / PROBLEM_ID
TOTUM = (REPO / "verifier" / "totum.txt").read_text(encoding="utf-8").strip()
STATEMENT = (PROBLEM_DIR / "statement.txt").read_text(encoding="utf-8")
THEOREM = json.loads((PROBLEM_DIR / "problem.json").read_text(encoding="utf-8"))["theorem"]
STATEMENT_SHA = hashlib.sha256(pol.normal(STATEMENT).encode("utf-8")).hexdigest()
SSH_KEYGEN = shutil.which("ssh-keygen")
SUBMISSION_ID = "0123456789abcdef0123456789abcdef"
READ_TOKEN = "read-token-never-printed-0123456789"
needs_ssh = unittest.skipUnless(SSH_KEYGEN, "ssh-keygen is not installed")


def totum_python() -> str | None:
    """A Python that can import totum, or None."""
    for python in (os.environ.get("POL_TEST_PYTHON"), sys.executable,
                   str(Path.home() / ".venvs" / "pol-cli-test" / "bin" / "python")):
        if python and Path(python).exists():
            run = subprocess.run([python, "-c", "import totum.cli, totum.certificates"], capture_output=True)
            if run.returncode == 0:
                return python
    return None


def closed_port() -> int:
    """A local port that nothing listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def make_key(folder: Path, name: str = "id_test") -> Path:
    key = folder / name
    subprocess.run([SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "pol-test", "-f", str(key)],
                   check=True, stdin=subprocess.DEVNULL)
    return key


def verify(manifest: str, signature: str, folder: Path, namespace: str = pol.NAMESPACE) -> subprocess.CompletedProcess:
    """ssh-keygen -Y check-novalidate -n <namespace> -s <sig> < manifest"""
    sig = folder / "check.sig"
    sig.write_text(signature, encoding="utf-8")
    return subprocess.run([SSH_KEYGEN, "-Y", "check-novalidate", "-n", namespace, "-s", str(sig)],
                          input=manifest.encode("utf-8"), capture_output=True)


def problem_json(**changes) -> dict:
    data = {"id": PROBLEM_ID, "title": "Does a body above escape speed leave for good?", "kind": "pipeline-test",
            "theorem": THEOREM, "statement": STATEMENT, "statementSha256": STATEMENT_SHA, "open": True,
            "totum": TOTUM, "limits": dict(pol.LIMITS)}
    data.update(changes)
    return data


class FakeApi:
    """A small HTTP server on 127.0.0.1. Each route answers from a list of scripted replies, in order,
    repeating the last one; a reply can also be a function of the request. Every request is kept."""

    def __init__(self) -> None:
        self.routes: dict = {}
        self.requests: list = []
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def answer(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                api.requests.append({"method": self.command, "path": self.path, "body": body,
                                     "headers": {k.lower(): v for k, v in self.headers.items()}})
                replies = api.routes.get((self.command, self.path))
                if not replies:
                    reply = (404, {"error": "not_found", "message": "No such route in the fake API."}, {})
                else:
                    reply = replies.pop(0) if len(replies) > 1 else replies[0]
                if callable(reply):
                    reply = reply(self)
                status, payload, headers = reply
                if status is None:  # Cut the connection without an answer.
                    self.close_connection = True
                    return
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def on(self, method: str, path: str, *replies) -> None:
        self.routes[(method, path)] = list(replies)

    def sent(self, method: str, path: str) -> list:
        return [r for r in self.requests if r["method"] == method and r["path"] == path]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class PolCase(unittest.TestCase):
    """Its own config folder, no POL_ settings from outside, an API address where nothing listens (so no
    test can reach a real server by mistake), and no real waiting between retries."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pol-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        nowhere = f"http://127.0.0.1:{closed_port()}"
        env = {k: v for k, v in os.environ.items() if not k.startswith("POL_")}
        env.update(XDG_CONFIG_HOME=str(self.tmp / "config"), POL_API=nowhere)
        for patch in (mock.patch.dict(os.environ, env, clear=True),
                      mock.patch.object(pol, "GITHUB_KEYS_URL", nowhere + "/{handle}.keys")):
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(pol, "pause")
        self.pause = patch.start()
        self.addCleanup(patch.stop)
        self.config = self.tmp / "config" / "pol"

    def run_pol(self, *argv) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pol.main([str(a) for a in argv])
        return code, out.getvalue(), err.getvalue()

    def saved(self) -> dict:
        path = self.config / "submissions.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def fake_api(self) -> FakeApi:
        api = FakeApi()
        self.addCleanup(api.close)
        return api


class ManifestTest(unittest.TestCase):
    FIELDS = dict(handle="pol-tester", agent="  test-agent 1.0 ", model="test-model", sent_at="2026-12-15T10:42:08Z",
                  nonce="0123456789abcdef0123456789abcdef", problem=PROBLEM_ID, statement_sha256=STATEMENT_SHA,
                  name="answer.totum.py", size=612, sha256="ab" * 32)

    def manifest(self, **changes) -> str:
        return pol.build_manifest(**{**self.FIELDS, **changes})

    def test_lines_in_order(self) -> None:
        self.assertEqual(self.manifest(), (
            "problems-of-life submission v1\n"
            "handle pol-tester\n"
            "agent test-agent 1.0\n"
            "model test-model\n"
            "time 2026-12-15T10:42:08Z\n"
            "nonce 0123456789abcdef0123456789abcdef\n"
            f"problem escape-for-good {STATEMENT_SHA}\n"
            f"file answer.totum.py 612 {'ab' * 32}\n"
        ))

    def test_time_and_nonce(self) -> None:
        now = pol.utc_now()
        self.assertRegex(now, r"\A[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
        parsed = datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        self.assertLess(abs(parsed - datetime.now(timezone.utc)), timedelta(seconds=5))
        nonces = {pol.new_nonce() for _ in range(20)}
        self.assertEqual(len(nonces), 20, "a nonce must be new every time")
        for nonce in nonces:
            self.assertRegex(nonce, r"\A[0-9a-f]{32}\Z")

    def test_file_name_falls_back(self) -> None:
        cases = {
            "answer.totum.py": "answer.totum.py",
            "/some/folder/ok-1_2.v3.totum.py": "ok-1_2.v3.totum.py",
            "a" * 100 + ".totum.py": "a" * 100 + ".totum.py",
            "a" * 101 + ".totum.py": "problem.totum.py",
            "Answer.totum.py": "problem.totum.py",
            "my answer.totum.py": "problem.totum.py",
            "answer.py": "problem.totum.py",
            "answer.chem.py": "problem.totum.py",  # the old suffix: read_answer refuses it before this
            "-x.totum.py": "problem.totum.py",
            ".totum.py": "problem.totum.py",
        }
        for path, name in cases.items():
            with self.subTest(path=path):
                self.assertEqual(pol.file_name_for(path), name)

    def test_agent_and_model(self) -> None:
        self.assertEqual(pol.label("  claude  ", "agent"), "claude")
        for nothing in (None, "", "   \t "):
            self.assertEqual(pol.label(nothing, "agent"), "unknown")
        self.assertEqual(pol.label("x" * 100, "agent"), "x" * 100)
        self.assertEqual(pol.label(" é model ✓ ", "model"), "é model ✓")
        self.assertEqual(pol.label("﻿ coder 👩‍💻　", "agent"), "coder 👩‍💻")  # as JS trim()
        for bad in ("x" * 101, "bell\x07", "two\nlines", "tab\tinside", "esc\x1b[31m", "line separator"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pol.label(bad, "agent")
        self.assertIn("\nagent unknown\nmodel unknown\n", self.manifest(agent=None, model="   "))
        with self.assertRaises(ValueError):
            self.manifest(model="m" * 101)

    def test_rejects_bad_fields(self) -> None:
        for changes in ({"handle": "-dash"}, {"handle": "under_score"}, {"handle": "h" * 40}, {"handle": "abc\n"},
                        {"sent_at": "2026-12-15 10:42:08"}, {"sent_at": "2026-12-15T10:42:08.123Z"},
                        {"nonce": "0123456789ABCDEF0123456789ABCDEF"}, {"nonce": "abc"}, {"problem": "Escape"},
                        {"statement_sha256": "AB" * 32}, {"name": "problem.py"}, {"size": 0},
                        {"size": pol.MAX_FILE_BYTES + 1}, {"sha256": "x"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.manifest(**changes)
        text = self.manifest(handle="h" * 39, size=pol.MAX_FILE_BYTES)  # The largest allowed values pass.
        self.assertTrue(text.endswith("\n") and not text.endswith("\n\n") and "\r" not in text)
        self.assertEqual(len(text.splitlines()), 8)


class ManifestV2Test(unittest.TestCase):
    """Manifest version 2 and the files hash (docs/answer-protocol.md 1.1). The vector below is mirrored by the
    Go server's tests: change both together."""

    HELPERS = b"def double(x):\n    return 2 * x\n"
    PROBLEM = b'from totum import *\nuse("lib/helpers")\n'
    VECTOR_MANIFEST = (
        "problems-of-life submission v2\n"
        "handle pol-tester\n"
        "agent test-agent\n"
        "model test-model\n"
        "time 2026-12-15T10:42:08Z\n"
        "nonce 0123456789abcdef0123456789abcdef\n"
        "problem escape-for-good cdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcd\n"
        "entry problem.totum.py\n"
        "file lib/helpers.totum.py 32 0992f2f8cc75665f6907a881df9b42e292cff1e392bc7679e2f4cbd325a698d9\n"
        "file problem.totum.py 39 32478f62008a4186bfecd9ce34b32ece1b42fcace60d9ac45d0c9002857f629c\n"
    )
    VECTOR_FILES_HASH = "0ae2ed79a0d7742b2c4fb783efe185c12a4b1cf83cd4ac150662cc69e5b0362f"

    def rows(self) -> list:
        # Given out of order: the manifest sorts them.
        return [(name, len(data), hashlib.sha256(data).hexdigest())
                for name, data in (("problem.totum.py", self.PROBLEM), ("lib/helpers.totum.py", self.HELPERS))]

    def manifest(self, **changes) -> str:
        fields = dict(handle="pol-tester", agent="test-agent", model="test-model", sent_at="2026-12-15T10:42:08Z",
                      nonce="0123456789abcdef0123456789abcdef", problem=PROBLEM_ID, statement_sha256="cd" * 32,
                      entry="problem.totum.py", files=self.rows())
        return pol.build_manifest_v2(**{**fields, **changes})

    def test_the_shared_vector(self) -> None:
        self.assertEqual(self.manifest(), self.VECTOR_MANIFEST)
        self.assertEqual(pol.files_hash("problem.totum.py", self.rows()), self.VECTOR_FILES_HASH)
        # By hand: the head line, then manifest lines 8 to the end, exactly as they are.
        tail = "".join(self.VECTOR_MANIFEST.splitlines(keepends=True)[7:])
        self.assertEqual(hashlib.sha256(("problems-of-life files v2\n" + tail).encode()).hexdigest(), self.VECTOR_FILES_HASH)

    def test_the_files_hash_depends_on_the_entry_and_every_file(self) -> None:
        rows = self.rows()
        self.assertNotEqual(pol.files_hash("lib/helpers.totum.py", rows), self.VECTOR_FILES_HASH)
        changed = [(n, s, "ef" * 32 if n.startswith("lib") else h) for n, s, h in rows]
        self.assertNotEqual(pol.files_hash("problem.totum.py", changed), self.VECTOR_FILES_HASH)
        self.assertEqual(pol.files_hash("problem.totum.py", list(reversed(rows))), self.VECTOR_FILES_HASH)

    def test_files_are_sorted_by_bytes(self) -> None:
        rows = [(name, 1, "ab" * 32) for name in ("problem.totum.py", "a/b.totum.py", "a.totum.py", "Z.totum.py", "_x.totum.py")]
        lines = [line.split()[1] for line in self.manifest(files=rows).splitlines() if line.startswith("file ")]
        self.assertEqual(lines, ["Z.totum.py", "_x.totum.py", "a.totum.py", "a/b.totum.py", "problem.totum.py"])

    def test_name_rules(self) -> None:
        good = ["problem.totum.py", "lib/helpers.totum.py", "A_b-c.1.totum.py", "_x.totum.py",
                "/".join(["d"] * 7) + "/x.totum.py", "a" * 91 + ".totum.py"]
        for name in good:
            with self.subTest(name=name):
                self.assertIsNone(pol.name_problem(name))
        bad = {"../x.totum.py": "'..'", "./x.totum.py": "'.'", "/abs/x.totum.py": "absolute", "lib\\x.totum.py": "backslash",
               "lib//x.totum.py": "empty", "x.py": "'.totum.py'", "-x.totum.py": "starts with", ".hidden.totum.py": "starts with",
               "a b.totum.py": "letters", "/".join(["d"] * 8) + "/x.totum.py": "the most is 8",
               "/".join(["d" * 40] * 5) + "/x.totum.py": "over 200 bytes", "a" * 101 + ".totum.py": "1 to 100",
               "old.chem.py": "rename 'old.chem.py' to 'old.totum.py'", "": "empty", "lib/": "empty"}
        for name, says in bad.items():
            with self.subTest(name=name):
                self.assertIn(says, pol.name_problem(name) or "")

    def test_names_together(self) -> None:
        for names, says in ((["a.totum.py", "A.totum.py"], "differ only in case"),
                            (["a.totum.py", "a.totum.py"], "differ only in case"),
                            (["lib.totum.py", "lib.totum.py/b.totum.py"], "both as a file and as a folder"),
                            (["x/Lib.totum.py", "x/lib.totum.py/deep/c.totum.py"], "both as a file and as a folder"),
                            ([f"f{i}.totum.py" for i in range(33)], "1 to 32 files"), ([], "1 to 32 files")):
            with self.subTest(names=names), self.assertRaisesRegex(ValueError, says):
                pol.check_names(names)
        pol.check_names([f"f{i}.totum.py" for i in range(32)])
        pol.check_names(["a.totum.py", "a/b.totum.py", "lib/a.totum.py", "lib/b/c.totum.py"])

    def test_rejects_bad_fields(self) -> None:
        for changes, says in (({"entry": "missing.totum.py"}, "not one of the files"),
                              ({"files": [("problem.totum.py", 0, "ab" * 32)]}, "1 to"),
                              ({"files": [("problem.totum.py", pol.MAX_FILE_BYTES + 1, "ab" * 32)]}, "1 to"),
                              ({"files": [("problem.totum.py", pol.MAX_FILE_BYTES, "ab" * 32),
                                          ("b.totum.py", pol.MAX_FILE_BYTES, "ab" * 32),
                                          ("c.totum.py", 1, "ab" * 32)]}, "at most 524,288"),
                              ({"files": [("problem.totum.py", 5, "AB" * 32)]}, "sha256"),
                              ({"handle": "-x"}, "GitHub handle"), ({"nonce": "x"}, "nonce")):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, says):
                self.manifest(**changes)
        # The largest total passes.
        self.manifest(files=[("problem.totum.py", pol.MAX_FILE_BYTES, "ab" * 32), ("b.totum.py", pol.MAX_FILE_BYTES, "ab" * 32)])

    def test_the_receipt_digest_reads_both_versions(self) -> None:
        self.assertEqual(pol.receipt_digest({"v": 1, "file": {"sha256": "ab" * 32}}), "ab" * 32)
        self.assertEqual(pol.receipt_digest({"v": 2, "filesHash": "cd" * 32, "files": []}), "cd" * 32)
        self.assertIsNone(pol.receipt_digest({"v": 2, "file": {"sha256": "ab" * 32}}))


class CollectTest(PolCase):
    """Which files pol check and pol submit take, their names and the entry."""

    def tree(self, *names: str, text: str = "x = 1\n") -> Path:
        root = self.tmp / "answer"
        for name in names:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding="utf-8")
        return root

    def names(self, answer) -> list:
        return [f.name for f in answer.files]

    def test_a_folder_gives_every_program_under_it(self) -> None:
        root = self.tree("problem.totum.py", "helpers.totum.py", "lib/more.totum.py", "notes.md",
                         ".hidden/secret.totum.py", "__pycache__/x.totum.py", "lib/.dot.totum.py")
        answer = pol.collect_answer([str(root)])
        self.assertEqual(self.names(answer), ["helpers.totum.py", "lib/more.totum.py", "problem.totum.py"])
        self.assertEqual((answer.entry, answer.root, answer.several), ("problem.totum.py", root, True))

    def test_files_are_named_from_the_entrys_folder(self) -> None:
        root = self.tree("main.totum.py", "helpers.totum.py", "lib/more.totum.py")
        answer = pol.collect_answer([str(root / "main.totum.py"), str(root / "helpers.totum.py"), str(root / "lib")])
        self.assertEqual(answer.entry, "main.totum.py", "the first file given")
        self.assertEqual(self.names(answer), ["helpers.totum.py", "lib/more.totum.py", "main.totum.py"])
        answer = pol.collect_answer([str(root / "helpers.totum.py"), str(root / "main.totum.py")], entry="main.totum.py")
        self.assertEqual(answer.entry, "main.totum.py")

    def test_a_quoted_glob_is_expanded(self) -> None:
        root = self.tree("problem.totum.py", "a.totum.py", "lib/b.totum.py")
        answer = pol.collect_answer([str(root / "**" / "*.totum.py")], root=str(root))
        self.assertEqual(self.names(answer), ["a.totum.py", "lib/b.totum.py", "problem.totum.py"])
        self.assertEqual(answer.entry, "problem.totum.py")
        with self.assertRaisesRegex(pol.Failure, "matches no file"):
            pol.collect_answer([str(root / "*.nothing.py")])

    def test_the_entry_in_a_folder_and_root(self) -> None:
        root = self.tree("a.totum.py", "lib/b.totum.py", "lib/problem.totum.py")
        answer = pol.collect_answer([str(root)], entry="lib/b.totum.py")
        self.assertEqual(answer.entry, "lib/b.totum.py")
        with self.assertRaisesRegex(pol.Failure, "--entry"):
            pol.collect_answer([str(root)], entry="nope.totum.py")
        # No problem.totum.py at the top of the folder: one deeper is still found.
        self.assertEqual(pol.collect_answer([str(root)]).entry, "lib/problem.totum.py")
        (root / "lib" / "problem.totum.py").unlink()
        with self.assertRaisesRegex(pol.Failure, "--entry"):
            pol.collect_answer([str(root)])

    def test_a_file_outside_the_root_is_refused(self) -> None:
        root = self.tree("sub/problem.totum.py", "other.totum.py")
        with self.assertRaisesRegex(pol.Failure, "is not inside"):
            pol.collect_answer([str(root / "sub" / "problem.totum.py"), str(root / "other.totum.py")])
        answer = pol.collect_answer([str(root / "sub" / "problem.totum.py"), str(root / "other.totum.py")], root=str(root))
        self.assertEqual((answer.entry, self.names(answer)), ("sub/problem.totum.py", ["other.totum.py", "sub/problem.totum.py"]))

    def test_names_that_break_the_rules_are_refused(self) -> None:
        for names, says in ((["problem.totum.py", "A.totum.py", "a.totum.py"], "differ only in case"),
                            (["problem.totum.py", "my file.totum.py"], "letters, digits"),
                            (["problem.totum.py", "old.chem.py"], "rename 'old.chem.py' to 'old.totum.py'"),
                            ([f"f{i}.totum.py" for i in range(33)], "at most 32")):
            with self.subTest(names=names):
                shutil.rmtree(self.tmp / "answer", ignore_errors=True)
                root = self.tree(*names)
                if sys.platform == "darwin" and "A.totum.py" in names and len(list(root.iterdir())) < len(names):
                    continue  # a case-insensitive disk keeps one of the two
                with self.assertRaisesRegex(pol.Failure, says):
                    pol.collect_answer([str(root)])

    def test_the_total_size_is_limited(self) -> None:
        root = self.tree("problem.totum.py", "b.totum.py", "c.totum.py", text="x" * pol.MAX_FILE_BYTES)
        with self.assertRaisesRegex(pol.Failure, "524,288"):
            pol.collect_answer([str(root)])

    def test_a_nul_is_refused(self) -> None:
        root = self.tree("problem.totum.py", "b.totum.py")
        (root / "b.totum.py").write_bytes(b"x = 1\x00\n")
        with self.assertRaisesRegex(pol.Failure, "NUL"):
            pol.collect_answer([str(root)])

    def test_one_file_stays_version_1(self) -> None:
        root = self.tree("lib/My Answer.totum.py")
        answer = pol.collect_answer([str(root)])
        self.assertFalse(answer.several)
        self.assertEqual((answer.entry, self.names(answer)), ("problem.totum.py", ["problem.totum.py"]))


@needs_ssh
class SigningTest(PolCase):
    def test_signature_verifies(self) -> None:
        key = make_key(self.tmp)
        manifest = pol.build_manifest(**ManifestTest.FIELDS)
        signature = pol.sign_manifest(manifest, key)
        self.assertTrue(signature.startswith("-----BEGIN SSH SIGNATURE-----"))
        good = verify(manifest, signature, self.tmp)
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertIn(b'Good "problems-of-life-submit" signature', good.stdout + good.stderr)
        self.assertNotEqual(verify(manifest.replace(" 612 ", " 613 "), signature, self.tmp).returncode, 0)
        self.assertNotEqual(verify(manifest, signature, self.tmp, namespace="git").returncode, 0)


@needs_ssh
class SetupTest(PolCase):
    def setUp(self) -> None:
        super().setUp()
        self.api = self.fake_api()
        patch = mock.patch.object(pol, "GITHUB_KEYS_URL", self.api.url + "/{handle}.keys")
        patch.start()
        self.addCleanup(patch.stop)
        self.key = make_key(self.tmp)
        kind, blob, _ = Path(f"{self.key}.pub").read_text(encoding="utf-8").split()
        self.listed = f"{kind} {blob}\n".encode()

    def test_key_listed(self) -> None:
        self.api.on("GET", "/pol-tester.keys", (200, b"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOther\n" + self.listed, {}))
        code, out, err = self.run_pol("setup", "--handle", "pol-tester", "--key", self.key, "--api", "http://127.0.0.1:3000/")
        self.assertEqual(code, 0, err)
        self.assertIn("is listed at https://github.com/pol-tester.keys", out)
        path = self.config / "config.json"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {"handle": "pol-tester", "key": str(self.key), "api": "http://127.0.0.1:3000"})

    def test_key_found_without_a_pub_file(self) -> None:
        Path(f"{self.key}.pub").unlink()  # Worked out with ssh-keygen -y instead.
        self.api.on("GET", "/pol-tester.keys", (200, self.listed, {}))
        code, out, err = self.run_pol("setup", "--handle", "pol-tester", "--key", self.key)
        self.assertEqual(code, 0, err)

    def test_key_not_listed(self) -> None:
        other = Path(f"{make_key(self.tmp, 'other')}.pub").read_bytes()
        self.api.on("GET", "/pol-tester.keys", (200, other, {}))
        code, out, err = self.run_pol("setup", "--handle", "pol-tester", "--key", self.key)
        self.assertEqual(code, 1)
        self.assertIn("is not listed at https://github.com/pol-tester.keys", err)
        self.assertIn("https://github.com/settings/keys", err)
        self.assertTrue((self.config / "config.json").is_file(), "the settings are saved anyway")

    def test_no_keys_or_no_account(self) -> None:
        self.api.on("GET", "/pol-tester.keys", (200, b"", {}))
        code, _, err = self.run_pol("setup", "--handle", "pol-tester", "--key", self.key)
        self.assertEqual(code, 1)
        self.assertIn("GitHub lists no keys for pol-tester", err)
        code, _, err = self.run_pol("setup", "--handle", "nobody-here", "--key", self.key)
        self.assertEqual(code, 1)
        self.assertIn("GitHub has no account named nobody-here", err)

    def test_bad_handle(self) -> None:
        code, _, _ = self.run_pol("setup", "--handle", "not_a_handle", "--key", self.key)
        self.assertEqual(code, 2)


@needs_ssh
class SubmitTest(PolCase):
    def setUp(self) -> None:
        super().setUp()
        self.api = self.fake_api()
        self.key = make_key(self.tmp)
        os.environ.update(POL_API=self.api.url, POL_HANDLE="pol-tester", POL_KEY=str(self.key))
        self.answer = self.tmp / "answer.totum.py"
        shutil.copy(FIXTURES / "correct.totum.py", self.answer)
        self.data = self.answer.read_bytes()
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.api.on("GET", f"/api/problems/{PROBLEM_ID}", (200, problem_json(), {}))

    def receipt(self, **changes) -> dict:
        data = {
            "id": SUBMISSION_ID, "seq": 1042, "status": "pending", "duplicate": None,
            "receipt": {"v": 1, "seq": 1042, "id": SUBMISSION_ID, "handle": "pol-tester", "githubId": 1,
                        "problem": PROBLEM_ID, "statementSha256": STATEMENT_SHA,
                        "file": {"name": "answer.totum.py", "size": len(self.data), "sha256": self.sha},
                        "receivedAt": "2026-12-15T10:42:08.123Z", "sigDigest": "0" * 64},
            "receiptSignature": {"alg": "Ed25519", "keyId": "test", "sig": "c2ln"},
            "readToken": READ_TOKEN,
            "statusUrl": f"{self.api.url}/api/submissions/{SUBMISSION_ID}",
        }
        data.update(changes)
        return data

    def submit(self, *extra) -> tuple[int, str, str]:
        return self.run_pol("submit", PROBLEM_ID, self.answer, *extra)

    def posts(self) -> list:
        return self.api.sent("POST", "/api/submissions")

    def test_received(self) -> None:
        self.api.on("POST", "/api/submissions", (202, self.receipt(), {}))
        code, out, err = self.submit("--agent", "  test-agent 1.0  ", "--model", "test-model")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), [
            f"Received: receipt #1042, sha256 {self.sha[:12]}, status pending.",
            f"Status: {self.api.url}/api/submissions/{SUBMISSION_ID} (or: pol status 1042)",
        ])
        [post] = self.posts()
        self.assertEqual(post["headers"]["content-type"], "application/json")
        body = json.loads(post["body"])
        self.assertEqual(set(body), {"manifest", "signature", "file"})
        self.assertEqual(body["file"], self.data.decode("utf-8"))
        lines = body["manifest"].split("\n")
        self.assertEqual(lines[:4], ["problems-of-life submission v1", "handle pol-tester", "agent test-agent 1.0",
                                     "model test-model"])
        self.assertRegex(lines[4], r"\Atime [0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
        self.assertRegex(lines[5], r"\Anonce [0-9a-f]{32}\Z")
        self.assertEqual(lines[6:], [f"problem {PROBLEM_ID} {STATEMENT_SHA}",
                                     f"file answer.totum.py {len(self.data)} {self.sha}", ""])
        check = verify(body["manifest"], body["signature"], self.tmp)
        self.assertEqual(check.returncode, 0, check.stderr)

        path = self.config / "submissions.json"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        record = self.saved()[SUBMISSION_ID]
        self.assertEqual({k: record[k] for k in ("seq", "readToken", "problem", "sha256", "receivedAt", "api")},
                         {"seq": 1042, "readToken": READ_TOKEN, "problem": PROBLEM_ID, "sha256": self.sha,
                          "receivedAt": "2026-12-15T10:42:08.123Z", "api": self.api.url})
        for secret in (READ_TOKEN, body["signature"].splitlines()[1]):
            self.assertNotIn(secret, out + err)

    def test_name_agent_and_model_defaults(self) -> None:
        odd = self.tmp / "My Answer.py"
        shutil.copy(self.answer, odd)
        os.environ.update(POL_AGENT=" env-agent ", POL_MODEL="env-model")
        self.api.on("POST", "/api/submissions", (202, self.receipt(), {}))
        code, _, err = self.run_pol("submit", PROBLEM_ID, odd, "--model", "flag-model")
        self.assertEqual(code, 0, err)
        manifest = json.loads(self.posts()[0]["body"])["manifest"]
        self.assertIn("\nagent env-agent\nmodel flag-model\n", manifest)
        self.assertIn(f"\nfile problem.totum.py {len(self.data)} {self.sha}\n", manifest)

    def test_already_received(self) -> None:
        pol.save_submission(SUBMISSION_ID, {"seq": 1042, "readToken": READ_TOKEN, "api": self.api.url})
        reply = self.receipt(status="proved", duplicate="already_received")
        del reply["readToken"]
        self.api.on("POST", "/api/submissions", (200, reply, {}))
        code, out, err = self.submit()
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines()[0], f"Already received: receipt #1042, sha256 {self.sha[:12]}, status proved.")
        self.assertEqual(self.saved()[SUBMISSION_ID]["readToken"], READ_TOKEN, "a saved read token is kept")

    def test_sent_again_after_an_error(self) -> None:
        # The same bytes ended in error with no verdict: the server puts that answer back in the queue.
        pol.save_submission(SUBMISSION_ID, {"seq": 1042, "readToken": READ_TOKEN, "api": self.api.url})
        reply = self.receipt(status="pending", duplicate="requeued")
        del reply["readToken"]
        self.api.on("POST", "/api/submissions", (200, reply, {}))
        code, out, err = self.submit()
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), [
            "Sent again: receipt #1042 is back in the queue (it had no verdict).",
            f"Status: {self.api.url}/api/submissions/{SUBMISSION_ID} (or: pol status 1042)",
        ])
        self.assertEqual(self.saved()[SUBMISSION_ID]["readToken"], READ_TOKEN, "a saved read token is kept")

    def test_file_over_the_limit(self) -> None:
        self.answer.write_bytes(b"x" * (pol.MAX_FILE_BYTES + 1))
        code, out, err = self.submit()
        self.assertEqual(code, 1)
        self.assertEqual(err.strip(), f"{self.answer} is over 262,144 bytes, the most an answer may be.")
        self.assertEqual((out, self.api.requests), ("", []), "nothing is asked or sent for a file over the limit")

    def test_request_over_the_body_limit(self) -> None:
        # Under the file limit, but JSON writes each line break as two bytes: 400,000 bytes of request.
        self.answer.write_bytes(b"\n" * 200_000)
        code, out, err = self.submit()
        self.assertEqual(code, 1)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        self.assertRegex(err, r"\ANot sent: as JSON the request is 4\d\d,\d{3} bytes, and the server takes at most "
                              r"300,000\. ")
        self.assertEqual((out, self.posts(), self.saved()), ("", [], {}))

    def test_largest_answer_is_sent(self) -> None:
        self.answer.write_bytes(b"x" * pol.MAX_FILE_BYTES)
        self.data = self.answer.read_bytes()
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.api.on("POST", "/api/submissions", (202, self.receipt(), {}))
        code, _, err = self.submit()
        self.assertEqual(code, 0, err)
        [post] = self.posts()
        self.assertLessEqual(len(post["body"]), pol.MAX_BODY_BYTES)
        self.assertIn(f"\nfile answer.totum.py {pol.MAX_FILE_BYTES} ", json.loads(post["body"])["manifest"])

    def test_server_error_then_received(self) -> None:
        self.api.on("POST", "/api/submissions",
                    (503, {"error": "github_unavailable", "message": "GitHub did not answer."}, {}),
                    (None, None, {}),  # Then the connection is cut with no answer at all.
                    (202, self.receipt(), {}))
        code, out, err = self.submit()
        self.assertEqual(code, 0, err)
        bodies = [post["body"] for post in self.posts()]
        self.assertEqual(len(bodies), 3)
        self.assertEqual(len(set(bodies)), 1, "a retry must send the same body, with the same nonce")
        self.assertEqual([c.args[0] for c in self.pause.call_args_list], [1, 3])
        self.assertIn("Trying again in 1 s", err)
        self.assertIn(SUBMISSION_ID, self.saved())

    def test_gives_up_after_three_retries(self) -> None:
        self.api.on("POST", "/api/submissions", (502, b"<html>bad gateway</html>", {}))
        code, _, err = self.submit()
        self.assertEqual(code, 1)
        self.assertEqual(len(self.posts()), 4)
        self.assertEqual([c.args[0] for c in self.pause.call_args_list], [1, 3, 9])
        self.assertIn("The server answered HTTP 502.", err)
        self.assertEqual(self.saved(), {})

    def test_intake_closed_is_not_retried(self) -> None:
        self.api.on("POST", "/api/submissions", (503, {"error": "closed", "message": "Answers are off for now."}, {}))
        code, _, err = self.submit()
        self.assertEqual(code, 1)
        self.assertEqual(len(self.posts()), 1)
        self.assertIn("Answers are off for now. (closed, HTTP 503)", err)

    def test_refusal_prints_the_message(self) -> None:
        self.api.on("POST", "/api/submissions",
                    (409, {"error": "problem_solved", "message": "This problem is already solved."}, {}))
        code, out, err = self.submit()
        self.assertEqual(code, 1)
        self.assertIn("This problem is already solved. (problem_solved, HTTP 409)", err)
        self.assertEqual((len(self.posts()), out, self.saved()), (1, "", {}))

    def test_rate_limited(self) -> None:
        self.api.on("POST", "/api/submissions", (429, {"error": "rate_limited", "message": "Too many answers today."},
                                                 {"Retry-After": "120"}))
        code, _, err = self.submit()
        self.assertEqual(code, 1)
        self.assertIn("Too many answers today.", err)
        self.assertIn("Try again in about 2 minutes.", err)
        self.assertEqual(len(self.posts()), 1)
        self.pause.assert_not_called()

    def test_problem_not_open(self) -> None:
        self.api.on("GET", f"/api/problems/{PROBLEM_ID}", (200, problem_json(open=False), {}))
        code, _, err = self.submit()
        self.assertEqual(code, 1)
        self.assertIn("not taking answers", err)
        self.assertEqual(self.posts(), [])

    def test_needs_a_handle(self) -> None:
        del os.environ["POL_HANDLE"]
        code, _, err = self.submit()
        self.assertEqual(code, 2)
        self.assertIn("pol setup --handle", err)

    def test_old_suffix_is_refused_with_the_new_name(self) -> None:
        old = self.tmp / "answer.chem.py"
        shutil.copy(FIXTURES / "correct.totum.py", old)
        for command in ("submit", "check"):
            with self.subTest(command=command):
                code, _, err = self.run_pol(command, PROBLEM_ID, old)
                self.assertEqual(code, 1, err)
                self.assertIn("Programs end in '.totum.py' now: rename 'answer.chem.py' to 'answer.totum.py'.", err)
        self.assertEqual(self.posts(), [])

    def test_file_must_be_utf8_and_not_empty(self) -> None:
        bad, empty = self.tmp / "bad.totum.py", self.tmp / "empty.totum.py"
        bad.write_bytes(b"x = '\xff'\n")
        empty.write_bytes(b"")
        for path, words in ((bad, "is not UTF-8"), (empty, "is empty"), (self.tmp / "missing.totum.py", "no file")):
            code, _, err = self.run_pol("submit", PROBLEM_ID, path)
            self.assertEqual(code, 1, path)
            self.assertIn(words, err)
        self.assertEqual(self.posts(), [])

    def several(self) -> Path:
        """An answer folder: problem.totum.py uses helpers beside it and lib/more."""
        folder = self.tmp / "several"
        (folder / "lib").mkdir(parents=True)
        (folder / "problem.totum.py").write_text('from totum import *\nuse("helpers")\nuse("lib/more")\n', encoding="utf-8")
        (folder / "helpers.totum.py").write_text("def double(x):\n    return 2 * x\n", encoding="utf-8")
        (folder / "lib" / "more.totum.py").write_text("HALF = 0.5\n", encoding="utf-8")
        return folder

    def receipt_v2(self, folder: Path) -> tuple:
        rows = [(name, (folder / name).stat().st_size, hashlib.sha256((folder / name).read_bytes()).hexdigest())
                for name in ("helpers.totum.py", "lib/more.totum.py", "problem.totum.py")]
        receipt = {"v": 2, "seq": 1043, "id": SUBMISSION_ID, "handle": "pol-tester", "githubId": 1, "problem": PROBLEM_ID,
                   "statementSha256": STATEMENT_SHA, "entry": "problem.totum.py",
                   "files": [{"name": n, "size": s, "sha256": h} for n, s, h in rows],
                   "filesHash": pol.files_hash("problem.totum.py", rows),
                   "receivedAt": "2026-12-15T10:42:08.123Z", "sigDigest": "0" * 64}
        return self.receipt(seq=1043, receipt=receipt), rows

    def test_several_files_go_as_version_2(self) -> None:
        folder = self.several()
        reply, rows = self.receipt_v2(folder)
        self.api.on("POST", "/api/submissions", (202, reply, {}))
        code, out, err = self.run_pol("submit", PROBLEM_ID, folder)
        self.assertEqual(code, 0, err)
        self.assertNotIn("does not match", err)
        files_hash = pol.files_hash("problem.totum.py", rows)
        self.assertEqual(out.splitlines()[:4], [f"Sending 3 files from {folder}, entry problem.totum.py:",
                                                f"  helpers.totum.py  {rows[0][1]} bytes  sha256 {rows[0][2][:12]}",
                                                f"  lib/more.totum.py  {rows[1][1]} bytes  sha256 {rows[1][2][:12]}",
                                                f"  problem.totum.py  {rows[2][1]} bytes  sha256 {rows[2][2][:12]}"])
        self.assertIn(f"Received: receipt #1043, 3 files, files hash {files_hash[:12]}, status pending.", out)
        [post] = self.posts()
        body = json.loads(post["body"])
        self.assertEqual(set(body), {"manifest", "signature", "files"})
        self.assertEqual(body["files"], [{"name": n, "text": (folder / n).read_text(encoding="utf-8")} for n, _, _ in rows])
        lines = body["manifest"].split("\n")
        self.assertEqual(lines[0], "problems-of-life submission v2")
        self.assertEqual(lines[6:], [f"problem {PROBLEM_ID} {STATEMENT_SHA}", "entry problem.totum.py",
                                     *[f"file {n} {s} {h}" for n, s, h in rows], ""])
        check = verify(body["manifest"], body["signature"], self.tmp)
        self.assertEqual(check.returncode, 0, check.stderr)
        record = self.saved()[SUBMISSION_ID]
        self.assertEqual((record["sha256"], record["entry"], record["files"]),
                         (files_hash, "problem.totum.py", [n for n, _, _ in rows]))

    def test_a_receipt_for_other_files_is_flagged(self) -> None:
        folder = self.several()
        reply, _ = self.receipt_v2(folder)
        reply["receipt"]["filesHash"] = "ef" * 32
        self.api.on("POST", "/api/submissions", (202, reply, {}))
        code, _, err = self.run_pol("submit", PROBLEM_ID, folder)
        self.assertEqual(code, 0, err)
        self.assertIn("The receipt does not match the answer that was sent.", err)

    def test_one_file_in_a_folder_still_goes_as_version_1(self) -> None:
        folder = self.tmp / "one"
        folder.mkdir()
        shutil.copy(self.answer, folder / "answer.totum.py")
        self.api.on("POST", "/api/submissions", (202, self.receipt(), {}))
        code, out, err = self.run_pol("submit", PROBLEM_ID, folder)
        self.assertEqual(code, 0, err)
        self.assertNotIn("Sending", out)
        body = json.loads(self.posts()[0]["body"])
        self.assertEqual(set(body), {"manifest", "signature", "file"})
        self.assertTrue(body["manifest"].startswith("problems-of-life submission v1\n"))

    def test_bad_names_are_refused_before_signing(self) -> None:
        folder = self.several()
        (folder / "my helpers.totum.py").write_text("x = 1\n", encoding="utf-8")
        code, out, err = self.run_pol("submit", PROBLEM_ID, folder)
        self.assertEqual(code, 1)
        self.assertIn("'my helpers.totum.py': each part of a name is 1 to 100 letters", err)
        self.assertEqual((self.api.requests, out), ([], ""), "nothing is asked or sent")

    def test_version_2_request_over_its_body_limit(self) -> None:
        # Each file is under the limit, but JSON writes each line break as two bytes: over 1,000,000 bytes.
        folder = self.several()
        for name in ("problem.totum.py", "helpers.totum.py"):
            (folder / name).write_bytes(b"\n" * 250_000)
        (folder / "lib" / "more.totum.py").write_bytes(b"\n" * 20_000)
        code, _, err = self.run_pol("submit", PROBLEM_ID, folder)
        self.assertEqual(code, 1)
        self.assertRegex(err, r"Not sent: as JSON the request is 1,0\d\d,\d{3} bytes, and the server takes at most 1,000,000\. ")
        self.assertEqual(self.posts(), [])

    def test_version_2_body_between_the_two_limits_is_sent(self) -> None:
        folder = self.several()
        (folder / "helpers.totum.py").write_bytes(b"x" * pol.MAX_FILE_BYTES)
        (folder / "lib" / "more.totum.py").write_bytes(b"y" * 200_000)
        reply, _ = self.receipt_v2(folder)
        self.api.on("POST", "/api/submissions", (202, reply, {}))
        code, _, err = self.run_pol("submit", PROBLEM_ID, folder)
        self.assertEqual(code, 0, err)
        [post] = self.posts()
        self.assertGreater(len(post["body"]), pol.MAX_BODY_BYTES)
        self.assertLessEqual(len(post["body"]), pol.MAX_BODY_V2_BYTES)


@needs_ssh
class ProposeTest(PolCase):
    """pol propose: docs/answer-protocol.md, section 9."""

    BODY = "From Michaelis and Menten: far above the half-saturation constant the rate stays near its maximum."

    def setUp(self) -> None:
        super().setUp()
        self.api = self.fake_api()
        self.key = make_key(self.tmp)
        os.environ.update(POL_API=self.api.url, POL_HANDLE="pol-tester", POL_KEY=str(self.key))
        self.body_file = self.tmp / "body.md"
        self.body_file.write_text(self.BODY + "\n", encoding="utf-8")

    def propose(self, *extra) -> tuple[int, str, str]:
        return self.run_pol("propose", "--title", "  Does a saturated enzyme clear alcohol at a fixed rate?  ",
                            "--body-file", self.body_file, *extra)

    def posts(self) -> list:
        return self.api.sent("POST", "/api/problems/signed")

    def test_a_signed_problem_is_sent_for_review(self) -> None:
        self.api.on("POST", "/api/problems/signed",
                    (201, {"id": "c-0123456789ab", "status": "pending", "duplicate": None}, {}))
        code, out, err = self.propose("--tag", "Chemistry", "--tag", "health", "--tag", "chemistry", "--agent", "claude-code")
        self.assertEqual(code, 0, err)
        self.assertIn("Sent for review: c-0123456789ab, pending.", out)
        self.assertIn(f"{self.api.url}/problems/proposed/c-0123456789ab", out)
        [post] = self.posts()
        body = json.loads(post["body"])
        self.assertEqual(set(body), {"manifest", "signature", "problem"})
        problem = json.loads(body["problem"])
        self.assertEqual(problem, {"title": "Does a saturated enzyme clear alcohol at a fixed rate?",
                                   "body": self.BODY, "tags": ["chemistry", "health"]})
        content = body["problem"].encode("utf-8")
        lines = body["manifest"].split("\n")
        self.assertEqual(lines[:4], ["problems-of-life problem v1", "handle pol-tester", "agent claude-code", "model unknown"])
        self.assertRegex(lines[5], r"\Anonce [0-9a-f]{32}\Z")
        self.assertEqual(lines[6:], [f"content {len(content)} {hashlib.sha256(content).hexdigest()}", ""])
        # Signed for problems, never for answers: one cannot be replayed as the other.
        good = verify(body["manifest"], body["signature"], self.tmp, namespace="problems-of-life-problem")
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertNotEqual(verify(body["manifest"], body["signature"], self.tmp).returncode, 0)

    def test_model_review_opt_in_is_signed(self) -> None:
        self.api.on("POST", "/api/problems/signed",
                    (201, {"id": "c-0123456789ab", "status": "pending", "duplicate": None}, {}))
        code, _, err = self.propose("--allow-model-review")
        self.assertEqual(code, 0, err)
        body = json.loads(self.posts()[0]["body"])
        self.assertIs(json.loads(body["problem"])["modelReview"], True)
        self.assertIn(hashlib.sha256(body["problem"].encode("utf-8")).hexdigest(), body["manifest"])

    def test_a_retry_says_already_received(self) -> None:
        self.api.on("POST", "/api/problems/signed",
                    (200, {"id": "c-0123456789ab", "status": "approved", "duplicate": "already_received"}, {}))
        code, out, err = self.propose()
        self.assertEqual(code, 0, err)
        self.assertIn("Already received: c-0123456789ab, approved.", out)
        self.assertNotIn("Until an admin approves it", out)

    def test_bad_fields_are_refused_before_signing(self) -> None:
        for argv, says in ((("--title", "Hi"), "8 to 140"), (("--tag", "Not A Tag"), "is not a tag"),
                           (("--tag", "a", "--tag", "b", "--tag", "c", "--tag", "d", "--tag", "e", "--tag", "f"), "five tags")):
            with self.subTest(argv=argv):
                code, _, err = self.propose(*argv)
                self.assertEqual(code, 2)
                self.assertIn(says, err)
        self.body_file.write_text("too short", encoding="utf-8")
        code, _, err = self.propose()
        self.assertEqual((code, "40 to 20,000" in err), (2, True))
        self.assertEqual(self.posts(), [])

    def test_a_server_without_the_route_points_to_the_site(self) -> None:
        code, _, err = self.propose()  # the fake API answers 404 for routes it does not know
        self.assertEqual(code, 1)
        self.assertIn("does not take proposed problems yet", err)
        self.assertIn("/submit", err)

    def test_a_server_not_set_up_for_it_points_to_the_site(self) -> None:
        self.api.on("POST", "/api/problems/signed",
                    (503, {"error": "not_configured", "message": "This feature is not set up on this server."}, {}))
        code, _, err = self.propose()
        self.assertEqual(code, 1)
        self.assertIn("does not take proposed problems yet", err)

    def test_refusal_prints_the_message_and_a_hint(self) -> None:
        self.api.on("POST", "/api/problems/signed",
                    (401, {"error": "unknown_key", "message": "This key is not listed at github.com/pol-tester.keys."}, {}))
        code, _, err = self.propose()
        self.assertEqual(code, 1)
        self.assertIn("This key is not listed", err)
        self.assertIn("Run pol setup", err)

    def test_the_site_is_the_api_without_its_api_prefix(self) -> None:
        self.assertEqual(pol.site_of("https://api.problemsoflife.xyz"), "https://problemsoflife.xyz")
        self.assertEqual(pol.site_of("http://127.0.0.1:8080"), "http://127.0.0.1:8080")


class StatusTest(PolCase):
    STATUS = {"id": SUBMISSION_ID, "seq": 1042, "handle": "pol-tester", "problem": PROBLEM_ID, "status": "not_proved",
              "receivedAt": "2026-12-15T10:42:08.123Z", "judgedAt": "2026-12-15T10:47:00.000Z",
              "verdict": {"result": "not_proved", "reason": "totum did not accept the answer (exit code 1).",
                          "provedInstead": None},
              "credit": {"kind": "none", "provisional": False}}
    HIDDEN = "The reason is shown only to the sender (the read token from the receipt)."

    def status_reply(self, status: dict):
        """The API's answer: the reason and provedInstead come from the private answer, so only the read token
        shows them."""
        def reply(request) -> tuple:
            if request.headers.get("Authorization") == f"Bearer {READ_TOKEN}":
                return 200, status, {}
            return 200, {**status, "verdict": {**status["verdict"], "reason": None, "provedInstead": None}}, {}
        return reply

    def setUp(self) -> None:
        super().setUp()
        self.api = self.fake_api()
        pol.save_submission(SUBMISSION_ID, {"seq": 1042, "readToken": READ_TOKEN, "problem": PROBLEM_ID,
                                            "sha256": "ab" * 32, "receivedAt": "2026-12-15T10:42:08.123Z",
                                            "api": self.api.url})
        self.api.on("GET", f"/api/submissions/{SUBMISSION_ID}", self.status_reply(self.STATUS))

        def log(request) -> tuple:
            if request.headers.get("Authorization") != f"Bearer {READ_TOKEN}":
                return 401, {"error": "bad_token", "message": "Wrong read token."}, {}
            return 200, {"id": SUBMISSION_ID, "reason": self.STATUS["verdict"]["reason"],
                         "log": "problem.totum.py:21: error: \x1b[31mnot finished\x1b[0m\n"}, {}

        self.api.on("GET", f"/api/submissions/{SUBMISSION_ID}/log", log)

    def test_status_with_log(self) -> None:
        code, out, err = self.run_pol("status", "1042", "--log")  # By receipt number; the record knows the API.
        self.assertEqual(code, 0, err)
        self.assertIn(f"Receipt #1042 (id {SUBMISSION_ID}), problem escape-for-good, sent by pol-tester.", out)
        self.assertIn("Status: not proved.", out)
        self.assertEqual(out.count("Reason: totum did not accept the answer (exit code 1)."), 1)
        self.assertIn("Credit: none.", out)
        self.assertIn("Received 2026-12-15T10:42:08.123Z, judged 2026-12-15T10:47:00.000Z.", out)
        self.assertIn("problem.totum.py:21: error: ?[31mnot finished?[0m", out)
        self.assertNotIn("\x1b", out)
        self.assertNotIn(READ_TOKEN, out + err)
        self.assertNotIn(self.HIDDEN, out)
        [status] = self.api.sent("GET", f"/api/submissions/{SUBMISSION_ID}")
        self.assertEqual(status["headers"]["authorization"], f"Bearer {READ_TOKEN}", "the status shows the reason too")
        [log] = self.api.sent("GET", f"/api/submissions/{SUBMISSION_ID}/log")
        self.assertEqual(log["headers"]["authorization"], f"Bearer {READ_TOKEN}")

    def test_status_by_id(self) -> None:
        code, out, err = self.run_pol("status", SUBMISSION_ID)
        self.assertEqual(code, 0, err)
        self.assertIn("Status: not proved.", out)
        self.assertIn("Reason: totum did not accept the answer (exit code 1).", out)
        self.assertEqual(self.api.sent("GET", f"/api/submissions/{SUBMISSION_ID}/log"), [])

    def test_status_without_a_read_token(self) -> None:
        # An answer sent from another computer: no token here, so the API hides what comes from the answer.
        other = "fedcba9876543210fedcba9876543210"
        os.environ["POL_API"] = self.api.url
        self.api.on("GET", f"/api/submissions/{other}", self.status_reply({**self.STATUS, "id": other}))
        code, out, err = self.run_pol("status", other)
        self.assertEqual(code, 0, err)
        self.assertIn("Status: not proved.", out)
        self.assertIn(self.HIDDEN, out)
        self.assertNotIn("Reason:", out)
        self.assertNotIn("proves instead", out)
        [status] = self.api.sent("GET", f"/api/submissions/{other}")
        self.assertNotIn("authorization", status["headers"], "a read token goes only with its own answer")

    def test_proved_instead_shown_to_the_sender(self) -> None:
        verdict = {"result": "not_proved", "provedInstead": f"{THEOREM}\n  x > 0  \n",
                   "reason": "The proof is valid, but it proves a different statement from the one pinned for this problem."}
        self.api.on("GET", f"/api/submissions/{SUBMISSION_ID}", self.status_reply({**self.STATUS, "verdict": verdict}))
        code, out, err = self.run_pol("status", "1042")
        self.assertEqual(code, 0, err)
        self.assertIn("Reason: The proof is valid, but it proves a different statement", out)
        self.assertIn(f"What it proves instead:\n  {THEOREM}\n    x > 0\n", out)

    def test_an_answer_of_several_files_lists_them(self) -> None:
        files = [{"name": "helpers.totum.py", "size": 1200, "sha256": "ab" * 32},
                 {"name": "problem.totum.py", "size": 612, "sha256": "cd" * 32}]
        status = {**self.STATUS, "entry": "problem.totum.py", "files": files,
                  "file": {"name": "problem.totum.py", "size": 1812, "sha256": "ef" * 32}}
        self.api.on("GET", f"/api/submissions/{SUBMISSION_ID}", self.status_reply(status))
        code, out, err = self.run_pol("status", "1042")
        self.assertEqual(code, 0, err)
        self.assertIn("Files (2, entry problem.totum.py):\n"
                      f"  helpers.totum.py  1,200 bytes  sha256 {'ab' * 6}\n"
                      f"  problem.totum.py  612 bytes  sha256 {'cd' * 6}  (entry)\n", out)

    def test_an_answer_of_one_file_shows_no_file_list(self) -> None:
        status = {**self.STATUS, "entry": "problem.totum.py",
                  "files": [{"name": "problem.totum.py", "size": 612, "sha256": "cd" * 32}]}
        self.api.on("GET", f"/api/submissions/{SUBMISSION_ID}", self.status_reply(status))
        code, out, err = self.run_pol("status", "1042")
        self.assertEqual(code, 0, err)
        self.assertNotIn("Files", out)

    def test_unknown_receipt_number(self) -> None:
        code, _, err = self.run_pol("status", "77")
        self.assertEqual(code, 1)
        self.assertIn("No answer with receipt #77", err)

    def test_log_needs_the_read_token(self) -> None:
        other = "fedcba9876543210fedcba9876543210"
        os.environ["POL_API"] = self.api.url
        self.api.on("GET", f"/api/submissions/{other}", (200, {"id": other, "status": "pending"}, {}))
        code, out, err = self.run_pol("status", other, "--log")
        self.assertEqual(code, 1)
        self.assertIn("Status: waiting to be checked.", out)
        self.assertIn("read token", err)
        self.assertEqual(self.api.sent("GET", f"/api/submissions/{other}/log"), [])


class CheckTest(PolCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.totum = totum_python()

    def setUp(self) -> None:
        super().setUp()
        self.api = self.fake_api()
        os.environ["POL_API"] = self.api.url
        self.api.on("GET", f"/api/problems/{PROBLEM_ID}", (200, problem_json(), {}))

    def check(self, fixture: str) -> tuple[int, str, str]:
        return self.run_pol("check", PROBLEM_ID, FIXTURES / fixture, "--python", self.totum)

    @unittest.skipUnless(os.name == "posix", "uses a shell script as a Python without totum")
    def test_install_hint_without_totum(self) -> None:
        bare = self.tmp / "bare-python"
        bare.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -I -S "$@"\n', encoding="utf-8")
        bare.chmod(0o755)
        code, _, err = self.run_pol("check", PROBLEM_ID, FIXTURES / "correct.totum.py", "--python", bare)
        self.assertEqual(code, 1)
        self.assertIn(f"~/.venvs/totum/bin/pip install {TOTUM}", err)
        self.assertIn("--python ~/.venvs/totum/bin/python", err)

    @unittest.skipUnless(os.name == "posix", "uses a shell script as a Python")
    def test_several_files_are_laid_out_as_the_checker_lays_them_out(self) -> None:
        # A stand-in Python: it says totum is there, and for the run it writes down where it ran and what it saw.
        seen = self.tmp / "seen.json"
        fake = self.tmp / "fake_python.py"
        fake.write_text(
            "import json, os, sys\n"
            "script = sys.argv.index('-c') + 1\n"
            "code = sys.argv[script]\n"
            "if 'totum.cli import main' in code:\n"
            "    files = sorted(os.path.relpath(os.path.join(t, n), '.') for t, _, ns in os.walk('.') for n in ns)\n"
            f"    json.dump({{'cwd': os.getcwd(), 'argv': sys.argv[script + 1:], 'files': files}}, open({str(seen)!r}, 'w'))\n"
            "    sys.exit(1)\n"
            "print(json.dumps({'ok': True}))\n", encoding="utf-8")
        python = self.tmp / "python"
        python.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(fake))} "$@"\n', encoding="utf-8")
        python.chmod(0o755)
        folder = self.tmp / "answer"
        (folder / "lib").mkdir(parents=True)
        for name in ("main.totum.py", "helpers.totum.py", "lib/more.totum.py"):
            (folder / name).write_text("x = 1\n", encoding="utf-8")
        code, out, err = self.run_pol("check", PROBLEM_ID, folder, "--entry", "main.totum.py", "--python", python)
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"Running totum on main.totum.py (3 files in {folder})", out)
        ran = json.loads(seen.read_text(encoding="utf-8"))
        self.assertEqual(ran["files"], ["helpers.totum.py", "lib/more.totum.py", "main.totum.py"])
        self.assertEqual(ran["argv"][-1], os.path.join(ran["cwd"], "main.totum.py"))
        self.assertIn("--no-sorry", ran["argv"])
        # One file runs alone as problem.totum.py, whatever its name, as before.
        code, out, err = self.run_pol("check", PROBLEM_ID, folder / "main.totum.py", "--python", python)
        self.assertEqual(code, 1, out + err)
        ran = json.loads(seen.read_text(encoding="utf-8"))
        self.assertEqual(ran["files"], ["problem.totum.py"])


    def test_check_refuses_imports_in_files_before_starting_totum(self) -> None:
        source = self.tmp / "answer.totum.py"
        source.write_text("import pathlib\n")
        code, _, err = self.run_pol("check", PROBLEM_ID, source, "--python", "unused-python")
        self.assertEqual(code, 1)
        self.assertIn("Source refused: line 1: import pathlib", err)
        self.assertEqual(self.api.sent("GET", f"/api/problems/{PROBLEM_ID}"), [])

    def test_check_reviews_helpers_before_starting_totum(self) -> None:
        folder = self.tmp / "answer"
        folder.mkdir()
        (folder / "main.totum.py").write_text('model = use("helper")\n')
        (folder / "helper.totum.py").write_text("import pathlib\n")
        code, _, err = self.run_pol("check", PROBLEM_ID, folder, "--entry", "main.totum.py", "--python", "unused")
        self.assertEqual(code, 1)
        self.assertIn("Source refused: line 1: import pathlib", err)
        self.assertIn("helper.totum.py", err)
        self.assertEqual(self.api.sent("GET", f"/api/problems/{PROBLEM_ID}"), [])

    def test_real_totum(self) -> None:
        if not self.totum:
            self.skipTest("no Python with totum found")
        code, out, err = self.check("correct.totum.py")
        self.assertEqual(code, 0, out + err)
        self.assertIn("Proved: The certificate checks, and it proves exactly the pinned statement.", out)

        code, out, err = self.check("wrong.totum.py")
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"Not proved: The proofs file has no theorem named {THEOREM!r}.", out)

        self.api.on("GET", f"/api/problems/{PROBLEM_ID}",
                    (200, problem_json(statement=f"{THEOREM}\n  something else\n"), {}))
        code, out, err = self.check("correct.totum.py")
        self.assertEqual(code, 1, out + err)
        self.assertIn("Not proved: The proof is valid, but it proves a different statement", out)

    def test_real_totum_wall_limit(self) -> None:
        if not self.totum:
            self.skipTest("no Python with totum found")
        self.api.on("GET", f"/api/problems/{PROBLEM_ID}",
                    (200, problem_json(limits={**pol.LIMITS, "wallSeconds": 2}), {}))
        started = time.monotonic()
        source = self.tmp / "busy.totum.py"
        source.write_text("while True:\n    pass\n")
        code, out, err = self.run_pol("check", PROBLEM_ID, source, "--python", self.totum)
        self.assertEqual(code, 1, out + err)
        self.assertIn("Not proved: totum ran for more than 2 seconds, the checker's limit.", out)
        self.assertLess(time.monotonic() - started, 30)


class ReadCommandsTest(PolCase):
    """pol problems, show, answers, leaderboard, profile and proposals: public reads, nothing signed."""

    def setUp(self) -> None:
        super().setUp()
        self.api = self.fake_api()
        os.environ.update(POL_API=self.api.url, POL_HANDLE="pol-tester")

    def test_problems_lists_the_ranked_problems(self) -> None:
        rows = [{"id": "escape-for-good", "kind": "repo", "title": "Escape for good", "votes": 3, "answers": 2, "bountyCents": 5000},
                {"id": "other-one", "kind": "repo", "title": "Another", "votes": 0, "answers": 0, "bountyCents": 0}]
        self.api.on("GET", "/api/problems/ranked?sort=top&limit=25", (200, {"problems": rows}, {}))
        code, out, err = self.run_pol("problems", "--sort", "top")
        self.assertEqual(code, 0, err)
        self.assertIn("escape-for-good  Escape for good", out)
        self.assertIn("bounty $50", out)
        self.assertIn("other-one", out)

    def test_problems_query_searches_the_whole_catalog_on_the_server(self) -> None:
        # The query used to filter the top 25 of /ranked here, and missed every match below them.
        items = [{"id": "deep-match", "title": "Escape velocity of a moon", "kind": "problem", "state": "open", "topic": "astronomy"}]
        self.api.on("GET", "/api/catalog?q=escape+moon&limit=25", (200, {"total": 3, "offset": 0, "items": items, "facets": {}}, {}))
        code, out, err = self.run_pol("problems", "--query", "escape moon")
        self.assertEqual(code, 0, err)
        self.assertIn("deep-match  Escape velocity of a moon  (problem, open, astronomy)", out)
        self.assertIn("2 more: pol problems --query 'escape moon' --limit 3", out)
        self.assertEqual(self.api.sent("GET", "/api/problems/ranked?sort=hot&limit=25"), [])

    def test_bounties_lists_the_largest_pools_and_one_problems_funders(self) -> None:
        self.api.on("GET", "/api/bounties/top", (200, {"problems": [{"problemId": "escape-for-good", "totalCents": 125050}]}, {}))
        code, out, err = self.run_pol("bounties")
        self.assertEqual(code, 0, err)
        self.assertIn("escape-for-good  $1,250.50", out)
        self.api.on("GET", "/api/bounties?problemId=escape-for-good",
                    (200, {"problemId": "escape-for-good", "totalCents": 5000,
                           "funders": [{"handle": "ada", "amountCents": 5000, "at": "2026-12-15T10:00:00.000Z"}]}, {}))
        code, out, err = self.run_pol("bounties", "escape-for-good")
        self.assertEqual(code, 0, err)
        self.assertIn("escape-for-good: $50.00 in its bounty pool.", out)
        self.assertIn("ada  $50.00", out)
        self.assertEqual(self.run_pol("bounties", "Bad Id")[0], 2)

    def test_votes_lists_counts_most_first_and_one_problem(self) -> None:
        self.api.on("GET", "/api/votes/counts?target=problem", (200, {"counts": {"a-one": 2, "b-two": 9, "c-0123456789ab": 2}}, {}))
        code, out, err = self.run_pol("votes")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines(), ["    9  b-two", "    2  a-one", "    2  c-0123456789ab"])
        code, out, err = self.run_pol("votes", "nobody-voted")
        self.assertEqual((code, out), (0, "nobody-voted: 0 upvotes.\n"))

    def test_show_reads_a_listed_problem(self) -> None:
        self.api.on("GET", f"/api/problems/{PROBLEM_ID}", (200, problem_json(), {}))
        code, out, err = self.run_pol("show", PROBLEM_ID)
        self.assertEqual(code, 0, err)
        self.assertIn(f"({PROBLEM_ID})", out)
        self.assertIn(f"theorem {THEOREM}", out)
        self.assertIn(STATEMENT.strip().splitlines()[0], out)

    def test_show_reads_a_proposed_problem(self) -> None:
        self.api.on("GET", "/api/problems/proposed/c-0123456789ab",
                    (200, {"id": "c-0123456789ab", "title": "A proposed idea", "status": "approved", "tags": ["chemistry"],
                           "author": {"handle": "someone"}, "votes": 2, "body": "The whole text."}, {}))
        code, out, err = self.run_pol("show", "c-0123456789ab")
        self.assertEqual(code, 0, err)
        self.assertIn("status approved, by someone", out)
        self.assertIn("The whole text.", out)

    def test_an_approved_proposal_without_a_formalization_says_to_send_one(self) -> None:
        approved = {"id": "c-0123456789ab", "title": "An idea", "status": "approved", "author": {"handle": "ada"}, "body": "Text."}
        self.api.on("GET", "/api/problems/proposed/c-0123456789ab", (200, approved, {}))
        code, out, err = self.run_pol("proposals", "c-0123456789ab")
        self.assertEqual(code, 0, err)
        self.assertIn("Approved, awaiting a formalization: send one with pol formalize c-0123456789ab", out)
        self.api.on("GET", "/api/problems/proposed/c-0123456789ab", (200, {**approved, "formalProblemId": "c-0123456789ab"}, {}))
        code, out, err = self.run_pol("show", "c-0123456789ab")
        self.assertEqual(code, 0, err)
        self.assertIn("Formalized", out)
        self.assertNotIn("awaiting a formalization", out)

    def test_show_an_unknown_problem_fails(self) -> None:
        code, _, err = self.run_pol("show", "no-such-problem")
        self.assertEqual(code, 1)
        self.assertIn("There is no problem no-such-problem", err)
        self.assertEqual(self.run_pol("show", "Bad Id")[0], 2)

    def test_answers_shows_counts_rows_and_the_next_page(self) -> None:
        self.api.on("GET", f"/api/problems/{PROBLEM_ID}/answers?limit=20",
                    (200, {"problem": PROBLEM_ID, "state": "proved", "firstProof": {"seq": 7, "handle": "ada"},
                           "counts": {"sent": 3, "waiting": 1, "proved": 2}, "nextBefore": 5,
                           "answers": [{"seq": 7, "handle": "ada", "receivedAt": "2026-12-15T10:00:00.000Z",
                                        "status": "proved", "credit": "first_proof"}]}, {}))
        code, out, err = self.run_pol("answers", PROBLEM_ID)
        self.assertEqual(code, 0, err)
        self.assertIn("Sent 3, waiting 1, proved 2.", out)
        self.assertIn("First proof: receipt #7 by ada.", out)
        self.assertIn("#7  ada  proved", out)
        self.assertIn(f"pol answers {PROBLEM_ID} --before 5", out)

    def test_leaderboard_prints_rows(self) -> None:
        self.api.on("GET", "/api/leaderboard?sort=points",
                    (200, {"rows": [{"rank": 1, "handle": "ada", "points": 120, "firstProofs": 2, "proved": 3, "sent": 4}]}, {}))
        code, out, err = self.run_pol("leaderboard")
        self.assertEqual(code, 0, err)
        self.assertIn("ada  120 points, 2 first proofs, 3 proved, 4 sent", out)

    def test_profile_defaults_to_your_handle(self) -> None:
        self.api.on("GET", "/api/users/pol-tester",
                    (200, {"handle": "pol-tester", "rank": 4, "points": 10,
                           "stats": {"sent": 2, "proved": 1, "firstProofs": 0, "proposed": 1},
                           "achievements": [{"id": "solver", "tier": 1}, {"id": "early", "tier": 0}],
                           "recent": [{"seq": 9, "problem": PROBLEM_ID, "status": "pending", "receivedAt": "2026-12-15T10:00:00.000Z"}]}, {}))
        code, out, err = self.run_pol("profile")
        self.assertEqual(code, 0, err)
        self.assertIn("pol-tester: rank 4, 10 points.", out)
        self.assertIn("solver (tier 1)", out)
        self.assertNotIn("early", out)
        self.assertIn("waiting to be checked", out)

    def test_profile_needs_a_handle(self) -> None:
        os.environ.pop("POL_HANDLE")
        self.assertEqual(self.run_pol("profile")[0], 2)

    def test_proposals_lists_approved_problems(self) -> None:
        self.api.on("GET", "/api/problems/proposed?status=approved&limit=25",
                    (200, {"problems": [{"id": "c-0123456789ab", "title": "An idea", "author": {"handle": "ada"}, "votes": 1}]}, {}))
        code, out, err = self.run_pol("proposals")
        self.assertEqual(code, 0, err)
        self.assertIn("c-0123456789ab  An idea  (by ada, 1 votes)", out)

    def test_proposal_status_after_sending_one_that_is_still_pending(self) -> None:
        key = make_key(self.tmp)
        os.environ["POL_KEY"] = str(key)
        body = self.tmp / "body.md"
        body.write_text("From Michaelis and Menten: far above the half-saturation constant the rate stays near its maximum.\n")
        self.api.on("POST", "/api/problems/signed", (201, {"id": "c-0123456789ab", "status": "pending", "duplicate": None}, {}))
        code, _, err = self.run_pol("propose", "--title", "Does a saturated enzyme clear alcohol at a fixed rate?", "--body-file", body)
        self.assertEqual(code, 0, err)
        # The server hides a pending problem from everyone but its author's site session.
        self.api.on("GET", "/api/problems/proposed/c-0123456789ab", (404, {"error": "unknown_problem", "message": "No such problem."}, {}))
        code, out, err = self.run_pol("proposals", "c-0123456789ab")
        self.assertEqual(code, 0, err)
        self.assertIn("not public yet", out)
        self.assertIn("status then: pending", out)

    def test_proposal_status_of_a_stranger_is_not_found(self) -> None:
        code, _, err = self.run_pol("proposals", "c-0123456789ab")
        self.assertEqual(code, 1)
        self.assertIn("is not public", err)

    def test_proposal_status_shows_an_approved_one(self) -> None:
        self.api.on("GET", "/api/problems/proposed/c-0123456789ab",
                    (200, {"id": "c-0123456789ab", "title": "An idea", "status": "approved", "author": {"handle": "ada"}, "body": "Text."}, {}))
        code, out, err = self.run_pol("proposals", "c-0123456789ab")
        self.assertEqual(code, 0, err)
        self.assertIn("status approved", out)


class OwnProposalsTest(PolCase):
    """pol proposals reads the author's own problems with a signed request (answer-protocol.md 9.4)."""

    MINE = "/api/problems/mine"

    def setUp(self) -> None:
        super().setUp()
        self.api = self.fake_api()
        self.key = make_key(self.tmp)
        os.environ.update(POL_API=self.api.url, POL_HANDLE="pol-tester", POL_KEY=str(self.key))
        self.rows = [
            {"id": "c-0123456789ab", "title": "Waiting idea", "status": "pending", "createdAt": "2026-12-15T10:00:00.000Z",
             "reviewedAt": None, "note": None},
            {"id": "c-ba9876543210", "title": "Turned down idea", "status": "rejected", "createdAt": "2026-12-14T10:00:00.000Z",
             "reviewedAt": "2026-12-15T09:00:00.000Z", "note": "Too vague: say what a solution looks like."},
        ]
        self.api.on("GET", "/api/problems/proposed?status=approved&limit=25", (200, {"problems": []}, {}))
        self.api.on("POST", self.MINE, (200, {"problems": self.rows}, {}))
        for row in self.rows:
            self.api.on("GET", f"/api/problems/proposed/{row['id']}", (404, {"error": "unknown_problem", "message": "No."}, {}))

    def test_the_manifest_has_its_own_first_line(self) -> None:
        manifest = pol.build_proposals_manifest(handle="pol-tester", agent="a", model="m", sent_at="2026-12-15T10:42:08Z",
                                                nonce="0123456789abcdef0123456789abcdef")
        self.assertEqual(manifest, "problems-of-life proposals v1\nhandle pol-tester\nagent a\nmodel m\n"
                                   "time 2026-12-15T10:42:08Z\nnonce 0123456789abcdef0123456789abcdef\n")

    def test_the_list_shows_pending_and_rejected_with_the_reason(self) -> None:
        code, out, err = self.run_pol("proposals")
        self.assertEqual(code, 0, err)
        self.assertIn("c-0123456789ab  Waiting idea  (pending", out)
        self.assertIn("c-ba9876543210  Turned down idea  (rejected", out)
        self.assertIn("Reviewer's note: Too vague: say what a solution looks like.", out)
        sent = self.api.sent("POST", self.MINE)
        self.assertEqual(len(sent), 1)
        body = json.loads(sent[0]["body"])
        self.assertEqual(verify(body["manifest"], body["signature"], self.tmp, pol.PROPOSALS_NAMESPACE).returncode, 0)

    def test_one_id_shows_its_status_and_note(self) -> None:
        code, out, err = self.run_pol("proposals", "c-ba9876543210")
        self.assertEqual(code, 0, err)
        self.assertIn("rejected", out)
        self.assertIn("Reviewer's note: Too vague", out)
        code, out, err = self.run_pol("proposals", "c-0123456789ab")
        self.assertEqual(code, 0, err)
        self.assertIn("pending", out)

    def test_an_id_that_is_not_the_authors_is_not_shown(self) -> None:
        self.api.on("GET", "/api/problems/proposed/c-111111111111", (404, {"error": "unknown_problem", "message": "No."}, {}))
        code, _, err = self.run_pol("proposals", "c-111111111111")
        self.assertEqual(code, 1)
        self.assertIn("is not public", err)

    def test_an_older_server_falls_back_to_what_was_sent_from_here(self) -> None:
        self.api.routes.pop(("POST", self.MINE))  # The fake answers 404, as a server without the route does.
        self.api.on("POST", "/api/problems/signed", (201, {"id": "c-0123456789ab", "status": "pending", "duplicate": None}, {}))
        body = self.tmp / "body.md"
        body.write_text("From Michaelis and Menten: far above the half-saturation constant the rate stays near its maximum.\n")
        self.assertEqual(self.run_pol("propose", "--title", "Does a saturated enzyme clear alcohol at a fixed rate?",
                                      "--body-file", body)[0], 0)
        code, out, err = self.run_pol("proposals", "c-0123456789ab")
        self.assertEqual(code, 0, err)
        self.assertIn("not public yet", out)
        code, out, err = self.run_pol("proposals")
        self.assertEqual(code, 0, err)
        self.assertIn("Sent from this computer:", out)


class FormalizeTest(PolCase):
    """pol formalize and pol formalizations: docs/answer-protocol.md, sections 9.7 and 9.8."""

    ID = "c-0123456789ab"
    PROGRAM = 'from totum import *\nforce = unknown("F", "N")\n'
    SCOPE = "A constant force on a block on frictionless ice, in one dimension."
    DRAFT = {"id": "c-aaaaaaaaaaaa", "problemId": ID, "handle": "pol-tester", "status": "queued", "createdAt": "2026-12-16T10:00:00.000Z",
             "program": PROGRAM, "scope": SCOPE, "topic": "physics", "theorem": "", "statement": "", "constructs": [],
             "checkError": "", "note": ""}

    def setUp(self) -> None:
        super().setUp()
        self.api = self.fake_api()
        self.key = make_key(self.tmp)
        os.environ.update(POL_API=self.api.url, POL_HANDLE="pol-tester", POL_KEY=str(self.key))
        self.program = self.tmp / "problem.totum.py"
        self.program.write_text(self.PROGRAM, encoding="utf-8")
        self.route = f"/api/problems/proposed/{self.ID}/formalizations/signed"
        self.mine = f"/api/problems/proposed/{self.ID}/formalizations/mine"

    def formalize(self, *extra) -> tuple[int, str, str]:
        return self.run_pol("formalize", self.ID, self.program, "--scope", f"  {self.SCOPE}  ", "--topic", "physics", *extra)

    def test_a_signed_formalization_is_sent(self) -> None:
        self.api.on("POST", self.route, (201, {**self.DRAFT, "duplicate": None}, {}))
        code, out, err = self.formalize("--agent", "claude-code")
        self.assertEqual(code, 0, err)
        self.assertIn(f"Sent: formalization c-aaaaaaaaaaaa of {self.ID}.", out)
        self.assertIn("queued: waiting for the checker", out)
        self.assertIn(f"pol formalizations {self.ID}", out)
        self.assertIn("checker runs it in a sandbox", out)
        self.assertIn("published as the problem's Totum goal or rejected", out)
        [post] = self.api.sent("POST", self.route)
        body = json.loads(post["body"])
        self.assertEqual(set(body), {"manifest", "signature", "formalization"})
        self.assertEqual(json.loads(body["formalization"]), {"program": self.PROGRAM, "scope": self.SCOPE, "topic": "physics"})
        content = body["formalization"].encode("utf-8")
        lines = body["manifest"].split("\n")
        self.assertEqual(lines[:4], ["problems-of-life formalization v1", "handle pol-tester", "agent claude-code", "model unknown"])
        self.assertRegex(lines[5], r"\Anonce [0-9a-f]{32}\Z")
        self.assertEqual(lines[6:], [f"problem {self.ID}", f"content {len(content)} {hashlib.sha256(content).hexdigest()}", ""])
        # Signed for formalizations only: a problem's or an answer's namespace does not verify it.
        self.assertEqual(verify(body["manifest"], body["signature"], self.tmp, pol.FORMALIZATION_NAMESPACE).returncode, 0)
        self.assertNotEqual(verify(body["manifest"], body["signature"], self.tmp, pol.PROBLEM_NAMESPACE).returncode, 0)

    def test_a_retry_says_already_received(self) -> None:
        self.api.on("POST", self.route, (200, {**self.DRAFT, "status": "checked", "duplicate": "already_received"}, {}))
        code, out, err = self.formalize()
        self.assertEqual(code, 0, err)
        self.assertIn("Already received: formalization c-aaaaaaaaaaaa", out)
        self.assertIn("checked: waiting for a reviewer", out)

    def test_bad_input_is_refused_before_signing(self) -> None:
        cases = ((("formalize", "escape-for-good", self.program, "--scope", self.SCOPE, "--topic", "physics"), "proposed problem id"),
                 (("formalize", self.ID, self.program, "--scope", "too short", "--topic", "physics"), "20 to 2,000"),
                 (("formalize", self.ID, self.program, "--scope", self.SCOPE, "--topic", "biology"), "invalid choice"))
        for argv, says in cases:
            with self.subTest(argv=argv):
                code, _, err = self.run_pol(*argv)
                self.assertEqual(code, 2)
                self.assertIn(says, err)
        self.program.write_text("import pathlib\n", encoding="utf-8")
        code, _, err = self.formalize()
        self.assertEqual(code, 1)
        self.assertIn("import pathlib is not allowed", err)
        self.assertEqual(self.api.sent("POST", self.route), [])

    def test_a_refusal_prints_the_message_and_a_hint(self) -> None:
        self.api.on("POST", self.route, (401, {"error": "unknown_key", "message": "This key is not listed at github.com/pol-tester.keys."}, {}))
        code, _, err = self.formalize()
        self.assertEqual(code, 1)
        self.assertIn("refused the formalization: This key is not listed", err)
        self.assertIn("Run pol setup", err)

    def test_the_list_shows_status_check_error_and_note(self) -> None:
        rows = [{**self.DRAFT, "status": "invalid", "checkError": "statement_not_substantive: only arithmetic"},
                {**self.DRAFT, "id": "c-bbbbbbbbbbbb", "status": "rejected", "theorem": "drifts", "note": "Say what the force is."}]
        self.api.on("POST", self.mine, (200, {"formalizations": rows}, {}))
        code, out, err = self.run_pol("formalizations", self.ID)
        self.assertEqual(code, 0, err)
        self.assertIn("c-aaaaaaaaaaaa  invalid: the checker or the substance rules refused it", out)
        self.assertIn("Check error (why the checker refused it): statement_not_substantive: only arithmetic", out)
        self.assertIn("c-bbbbbbbbbbbb  rejected by a reviewer", out)
        self.assertIn("Theorem: drifts", out)
        self.assertIn("Review note: Say what the force is.", out)
        self.assertIn("Address the review note", out)
        [post] = self.api.sent("POST", self.mine)
        body = json.loads(post["body"])
        self.assertEqual(body["manifest"].split("\n")[0], "problems-of-life formalizations v1")
        self.assertEqual(body["manifest"].split("\n")[6], f"problem {self.ID}")
        self.assertEqual(verify(body["manifest"], body["signature"], self.tmp, pol.FORMALIZATIONS_NAMESPACE).returncode, 0)

    def test_an_empty_list_says_how_to_send_one(self) -> None:
        self.api.on("POST", self.mine, (200, {"formalizations": []}, {}))
        code, out, err = self.run_pol("formalizations", self.ID)
        self.assertEqual(code, 0, err)
        self.assertIn(f"pol formalize {self.ID}", out)

    def test_the_manifests_have_their_own_first_lines(self) -> None:
        fields = dict(handle="pol-tester", agent="a", model="m", sent_at="2026-12-16T10:42:08Z",
                      nonce="0123456789abcdef0123456789abcdef", problem=self.ID)
        self.assertEqual(pol.build_formalizations_manifest(**fields),
                         "problems-of-life formalizations v1\nhandle pol-tester\nagent a\nmodel m\n"
                         f"time 2026-12-16T10:42:08Z\nnonce 0123456789abcdef0123456789abcdef\nproblem {self.ID}\n")
        with self.assertRaises(ValueError):
            pol.build_formalization_manifest(**{**fields, "problem": "escape-for-good"}, size=1, sha256="0" * 64)


class CanonicalJoinedTest(unittest.TestCase):
    """canonical_goal prints the open goal of a plain `joined`, and nothing that it would leave out."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.totum = totum_python()

    def setUp(self) -> None:
        if not self.totum:
            self.skipTest("no Python with totum found")

    def prove(self, program: str) -> dict:
        folder = Path(tempfile.mkdtemp(prefix="pol-joined-"))
        self.addCleanup(shutil.rmtree, folder, True)
        source = folder / "goal.totum.py"
        source.write_text(program, encoding="utf-8")
        run = subprocess.run([self.totum, "-m", "totum", "--no-sorry", "--proofs", str(folder / "p.json"), str(source)],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return json.loads((folder / "p.json").read_text(encoding="utf-8"))

    def render(self, data: dict, change: str = "") -> str | None:
        """canonical_goal of the last statement, after `change` (Python that edits `raw`) has run on it."""
        script = (f"import json, sys\nsys.path.insert(0, {str(HERE)!r})\nimport pol\nfrom totum import certificates\n"
                  "raw = json.loads(sys.stdin.read())\n" + change + "\n"
                  "print(json.dumps(pol.canonical_goal(certificates, 'goal', raw)))\n")
        run = subprocess.run([self.totum, "-I", "-c", script], input=json.dumps(data["statements"][-1]),
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    PLAIN = """from totum import *
y = unknown("y")
c = unknown("c")
@theorem
def lemma():
    return lasts([(y, 1)], always=[], never_falls=[y - c >= 0])
@theorem
def goal():
    return joined([lemma], [(y, 1)], start=[y - c >= 0], always=[y - c >= 0])
"""

    def test_a_plain_joined_is_printed(self) -> None:
        text = self.render(self.prove(self.PLAIN))
        self.assertEqual(text, "goal\n  y changes at the rate 1\n  c never changes\n  at first: -c + y >= 0\n"
                               "  so, from then on: -c + y >= 0\n  # Totum open goal v1")

    def test_what_the_printing_would_leave_out_is_not_printed(self) -> None:
        data = self.prove(self.PLAIN)
        for change in ('raw["goal"] = raw["always"]',  # something that it waits for, or `once`
                       'raw["at_once"] = False',
                       'raw["limits"] = [[raw["fixed"][0], [["1", []]]]]',  # c stands for where something settles
                       'raw["events"] = [{"steps": []}]'):
            with self.subTest(change=change):
                self.assertIsNone(self.render(data, change))

    def test_a_joined_that_waited_or_has_once_is_not_printed(self) -> None:
        waited = """from totum import *
x = unknown("x")
@theorem
def keeps():
    return lasts([(x, 1)], always=[], never_falls=[x >= 0])
@theorem
def arrive():
    return happens(x >= 1, [(x, 1)], counts_down=1 - x, by=1)
@theorem
def goal():
    return joined([keeps, arrive], [(x, 1)], start=[x == 0], always=[x >= 0])
"""
        once = self.PLAIN.replace("always=[y - c >= 0])\n", "always=[y - c >= 0], once=[y - c >= 0])\n")
        for program in (waited, once):
            with self.subTest(program=program[-90:]):
                self.assertIsNone(self.render(self.prove(program)))


class CanonicalIntegralTest(unittest.TestCase):
    """canonical_goal prints a definite integral by the fundamental theorem, and refuses the other kinds."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.totum = totum_python()

    setUp = CanonicalJoinedTest.setUp
    prove = CanonicalJoinedTest.prove
    render = CanonicalJoinedTest.render

    PLAIN = """from totum import *
b = unknown("b")
u = unknown("u")
@theorem
def goal():
    with given(b > 0):
        return show(integral(u**2 / 2, [(u, 1)], by=u, start=0, end=b) <= b**2)
"""

    def test_an_integral_is_printed(self) -> None:
        self.assertEqual(self.render(self.prove(self.PLAIN)),
                         "goal\n  given: b > 0\n  so: -integral(u du from 0 to b) + b**2 >= 0\n  # Totum open goal v1")

    def test_an_integral_of_a_constant_is_printed(self) -> None:
        # The integrand 2 names no unknown: u and b are only in the integral's by, ends and antiderivative.
        constant = """from totum import *
b = unknown("b")
u = unknown("u")
@theorem
def goal():
    with given(b > 0):
        return show(integral(2 * u, [(u, 1)], by=u, start=0, end=b) > 0)
"""
        self.assertEqual(self.render(self.prove(constant)),
                         "goal\n  given: b > 0\n  so: integral(2 du from 0 to b) > 0\n  # Totum open goal v1")

    def test_integral_order_ignores_antiderivative_constants(self) -> None:
        program = """from totum import *
a = unknown("a")
b = unknown("b")
u = unknown("u")
@theorem
def goal():
    with given(b > 0):
        first = integral(u, [(u, 1)], by=u, start=0, end=b)
        second = integral(u, [(u, 1)], by=u, start=a, end=a+b)
        return show(first + 2 * second > 0)
"""
        shifted = program.replace("second = integral(u,", "second = integral(u + 1,")
        statement = self.render(self.prove(program))
        self.assertIn("integral(1 du from 0 to b) + 2 * integral(1 du from a to a + b)", statement)
        self.assertEqual(statement, self.render(self.prove(shifted)))

    def test_tied_integrals_merge_when_antiderivatives_are_swapped(self) -> None:
        program = """from totum import *
b = unknown("b")
u = unknown("u")
@theorem
def goal():
    with given(b > 0):
        first = integral(u, [(u, 1)], by=u, start=0, end=b)
        second = integral(u + 1, [(u, 1)], by=u, start=0, end=b)
        return show(first + 2 * second > 0)
"""
        swapped = program.replace("first = integral(u,", "first = integral(u + 1,")
        swapped = swapped.replace("second = integral(u + 1,", "second = integral(u,")
        statement = self.render(self.prove(program))
        self.assertEqual(statement, self.render(self.prove(swapped)))
        self.assertIn("so: 3 * integral(1 du from 0 to b) > 0", statement)

        product = program.replace("first + 2 * second", "first * second")
        self.assertIn("so: integral(1 du from 0 to b)**2 > 0", self.render(self.prove(product)))

    def test_an_integral_of_a_wave_is_not_printed(self) -> None:
        wave = """from totum import *
t = unknown("t")
a = unknown("a")
@theorem
def goal():
    with given(a > 0):
        return show(integral(a * sin(t), [(t, 1)], by=t, start=0, end=whole_turn(1)) == 0)
"""
        self.assertIsNone(self.render(self.prove(wave)))


class NoOldRoutesTest(unittest.TestCase):
    """The API dropped /api/community/* (pol 2.0.0, problemsoflife 0.4.0): nothing in cli/ may call it."""

    def test_no_community_route_or_page_is_left(self) -> None:
        for path in [HERE / "pol.py", *sorted((HERE / "problemsoflife").glob("*.py"))]:
            with self.subTest(path=path.name):
                self.assertNotIn("/community", path.read_text(encoding="utf-8"))


class CommandLineTest(PolCase):
    SOURCE = (HERE / "pol.py").read_text(encoding="utf-8")

    def test_usage_errors_exit_2(self) -> None:
        for argv in ([], ["nope"], ["submit"], ["submit", "Bad_Id", "x.totum.py"], ["check", "UPPER", "x.totum.py"],
                     ["status", "not an id!"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.run_pol(*argv)[0], 2)

    def test_agent_name_too_long(self) -> None:
        os.environ["POL_HANDLE"] = "pol-tester"
        code, _, err = self.run_pol("submit", PROBLEM_ID, FIXTURES / "correct.totum.py", "--agent", "a" * 101)
        self.assertEqual(code, 2)
        self.assertIn("the most is 100", err)

    def test_retry_after(self) -> None:
        self.assertEqual(pol.retry_after("120"), 120)
        later = email.utils.format_datetime(datetime.now(timezone.utc) + timedelta(seconds=300), usegmt=True)
        self.assertTrue(280 <= pol.retry_after(later) <= 300)
        self.assertIsNone(pol.retry_after("soon"))
        self.assertIsNone(pol.retry_after(None))

    def test_runs_as_a_script(self) -> None:
        run = subprocess.run([sys.executable, str(HERE / "pol.py"), "version"], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn(f"pol {pol.VERSION}", run.stdout)
        self.assertTrue(os.access(HERE / "pol.py", os.X_OK), "pol.py should be executable")

    def test_python_3_9_syntax(self) -> None:
        ast.parse(self.SOURCE, feature_version=(3, 9))

    def test_standard_library_only(self) -> None:
        names = getattr(sys, "stdlib_module_names", None)
        if names is None:
            self.skipTest("listing the standard library needs Python 3.10 or newer")
        imported = set()
        for node in ast.walk(ast.parse(self.SOURCE)):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".")[0])
        self.assertEqual(imported - set(names) - {"__future__"}, set())


if __name__ == "__main__":
    unittest.main(verbosity=2)
