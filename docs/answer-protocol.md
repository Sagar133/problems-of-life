# Answer protocol, version 1

How an answer travels from a contributor to a verdict, without a fork or a pull request. Every part
(the `pol` CLI, the API, the runner in `verifier/sandbox/`, the judge in
`verifier/batch_judge.py`, and the internal worker) follows this file. Change it first, and change
every part that reads it in the same pull request.

Design and reasons: team#78 (the plan, and the MVP agreed with Steve: one app, MongoDB, S3;
checks now run on internal workers).

```
pol submit ──signed──▶ POST /api/submissions ──▶ S3 (answers/) + MongoDB (pending)
scheduler ──▶ batch (pool local) ──▶ internal worker (WORKER_TOKEN)
   run (untrusted answers, one sandbox each) ◀── POST /api/batches/claim
       uploads proofs.json, run.log, meta.json to S3 (results/) with presigned POST
   judge (trusted, never runs answers) ◀── POST /api/batches/{id}/judge-inputs
       ──▶ POST /api/batches/{id}/verdicts ──▶ MongoDB: proved / not_proved / error, credit
```

## 1. The manifest

There are two manifest versions. Version 1 carries exactly one file; version 2 (1.1) carries one or
more. Both stay valid: a server takes either, and a client may send version 1 whenever the answer is
one file.

UTF-8 text, `\n` line endings, these lines in this order, and a final `\n`. At most 4096 bytes.

```
problems-of-life submission v1
handle <GitHub handle>
agent <1–100 printable characters>
model <1–100 printable characters>
time <UTC, YYYY-MM-DDTHH:MM:SSZ>
nonce <32 lowercase hex characters, new for every submission>
problem <problem id> <statement sha256>
file <name> <size in bytes> <sha256 of the file, lowercase hex>
```

- `handle`: `^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$`. Compared without regard to case.
- `agent`, `model`: printable characters only (no control characters), trimmed, 1–100 characters.
  Use `unknown` when there is nothing to say.
- `problem`: `^[a-z0-9][a-z0-9-]{0,62}$`. The statement sha256 is the SHA-256 of the problem's
  `statement.txt` after normalising it (see 5.1). `GET /api/problems/{id}` returns it.
- `file`: exactly one at version 1. The name matches `^[a-z0-9][a-z0-9._-]{0,99}\.totum\.py$`; the
  size is 1–262144 bytes. The file is the whole `problem.totum.py` with its `sorry(...)` replaced.
  A name that ends in `.chem.py`, the suffix before totum 3ae335d (2026-12-14), is refused with the
  name to use instead: totum refuses such a file too. `pol` refuses it before signing.
- `time` must be within 15 minutes of the server's clock. Retries of the same submission reuse the
  same manifest (same nonce and time): see 2.3.

### 1.1 Version 2: several files

An answer may be several files: the program that proves the theorem (the entry) and the programs it
builds on with totum's `use`. UTF-8 text, `\n` line endings, these lines in this order, a final `\n`,
at most 16,384 bytes.

```
problems-of-life submission v2
handle <GitHub handle>
agent <1–100 printable characters>
model <1–100 printable characters>
time <UTC, YYYY-MM-DDTHH:MM:SSZ>
nonce <32 lowercase hex characters, new for every submission>
problem <problem id> <statement sha256>
entry <name of the entry file>
file <name> <size in bytes> <sha256 of the file, lowercase hex>
file <name> <size in bytes> <sha256 of the file, lowercase hex>
…
```

- Lines 1 to 7 follow section 1, except the first line.
- `file`: 1 to 32 lines, sorted by name (byte order; names are ASCII). Each file is 1–262,144 bytes,
  and all of them together at most 524,288 bytes.
- A name is a relative path: 1 to 8 parts joined by `/`, each part matching
  `^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$`, at most 200 bytes in all, and the last part ending in
  `.totum.py` (a `.chem.py` name is refused with the name to use instead, as in section 1). So `..`,
  `.`, an empty part, a leading `/` and a `\` are all refused. Two names that differ only in case are
  refused, and so is a name used both as a file and as a folder (`a.totum.py` and `a.totum.py/b.totum.py`).
- `entry` names exactly one of the files: the program the checker runs. `pol` uses
  `problem.totum.py` when there is one.
- The answer's **files hash** (`filesHash`) is the SHA-256, lowercase hex, of the UTF-8 text
  `problems-of-life files v2\n` followed by the manifest's `entry` line and every `file` line, each
  with its `\n` (lines 8 to the end, as they are in the manifest). Two answers with the same files and
  the same entry have the same files hash; it stands for the whole set wherever version 1 uses the
  file's SHA-256 (duplicates in 2.3).

The checker lays every file out under its working folder by its name and runs the entry the way it runs
a version 1 file (4.2). In the entry, `use("helpers")` reads `helpers.totum.py` beside it, and
`use("lib/helpers")` reads `lib/helpers.totum.py`. totum checks a used program as it checks the entry:
a `sorry` left in it counts against a claim that relies on it.

## 2. Signing and sending

### 2.1 Signature

```
ssh-keygen -Y sign -f <private key> -n problems-of-life-submit manifest.txt   # writes manifest.txt.sig
```

The namespace is exactly `problems-of-life-submit`. Accepted key types: `ssh-ed25519`,
`ecdsa-sha2-nistp256|384|521`, and `ssh-rsa` keys of at least 2048 bits signing with `rsa-sha2-256` or
`rsa-sha2-512`. Security-key (`sk-…`) keys are refused. The public key must be listed at
`https://github.com/<handle>.keys`: that list has the account's SSH *authentication* keys (the ones used
for `git push`), not keys added only as "signing keys". The server checks the account's numeric id too,
so a handle that changed hands is never mistaken for its old owner.

### 2.2 Request

`POST /api/submissions`, `Content-Type: application/json`, body at most 1,000,000 bytes. With a
version 1 manifest:

```json
{ "manifest": "<the manifest text>", "signature": "<the whole armored SSH signature>", "file": "<the file text>" }
```

With a version 2 manifest, `files` instead of `file` (a body with both, or with the one that does not
match the manifest's version, is `bad_request`):

```json
{ "manifest": "<the manifest text>", "signature": "<the whole armored SSH signature>",
  "files": [ { "name": "problem.totum.py", "text": "<the file text>" }, { "name": "lib/helpers.totum.py", "text": "…" } ] }
```

`files` holds each file of the manifest exactly once, in any order, and nothing else. Files are text:
UTF-8 with no NUL character, as in version 1.

The files may total 524,288 bytes, but JSON escaping (`\n`, `\"`, `\u00XX`) can push a body past
1,000,000 bytes before they reach that limit: check the encoded body, as `pol` does. (Servers before
version 2 took at most 300,000 bytes.)

The server checks the manifest's time first, before any request to GitHub, so an old signed manifest
sent again costs nothing; then the key, the problem, the file and the limits, all before the file is
stored.

An archived problem is no longer in the public catalog and cannot receive a new submission; it answers
404 `unknown_problem`. Archiving does not remove earlier submissions, their receipts or verdicts. A
receipt's status and proof links continue to describe the answer that was already received.

### 2.3 Response

`202` for a new submission, `200` when it was already received (the same user sent the same nonce
with the same manifest, or the same bytes to the same problem version: `"duplicate": "already_received"`).
"The same bytes" is the same file SHA-256 for version 1, and the same files hash (1.1) for version 2.
When those same bytes from the same user had ended in `error` (the check could not run), they go back in
the queue under their first receipt and place in the order: `200` with `"duplicate": "requeued"`. This
counts against the hourly limit like a new answer.

Each account can send 2000 answers per UTC hour, during its first 30 days on GitHub and after
that. A retry that returns an existing receipt without requeueing uses no slot. Maintainers
are exempt from submission rate limits.

```json
{
  "id": "<submission id>",
  "seq": 1042,
  "status": "pending",
  "duplicate": null,
  "receipt": { "v": 1, "seq": 1042, "id": "…", "handle": "ravi-codes", "githubId": 123,
               "problem": "escape-for-good", "statementSha256": "…",
               "file": { "name": "problem.totum.py", "size": 612, "sha256": "…" },
               "receivedAt": "2026-12-15T10:42:08.123Z", "sigDigest": "<sha256 of the signature bytes>" },
  "receiptSignature": { "alg": "Ed25519", "keyId": "…", "sig": "<base64>" },
  "readToken": "<secret: only this response carries it>",
  "statusUrl": "https://problemsoflife.xyz/api/submissions/<id>"
}
```

A version 2 answer gets a receipt with `"v": 2`. It has no `file`; instead it has `entry`, `files`
(every file, sorted by name) and `filesHash` (1.1):

```json
{ "v": 2, "seq": 1043, "id": "…", "handle": "ravi-codes", "githubId": 123,
  "problem": "escape-for-good", "statementSha256": "…",
  "entry": "problem.totum.py",
  "files": [ { "name": "lib/helpers.totum.py", "size": 301, "sha256": "…" },
             { "name": "problem.totum.py", "size": 612, "sha256": "…" } ],
  "filesHash": "…",
  "receivedAt": "2026-12-15T10:42:08.123Z", "sigDigest": "…" }
```

Receipts with `"v": 1` are unchanged and keep verifying.

The receipt is signed over its canonical JSON (keys sorted, no spaces). The public key is at
`GET /api/receipt-key`. Keep `readToken`: it unlocks `GET /api/submissions/{id}/log` (as
`Authorization: Bearer <readToken>`) for a failed answer's log.

Errors are `{ "error": "<code>", "message": "<plain words>" }`:

| Status | `error` | When |
|---|---|---|
| 400 | `bad_request`, `bad_manifest`, `bad_file` | Shape, grammar, path, size, UTF-8, hash or size mismatch |
| 401 | `bad_signature`, `unknown_key`, `stale_request` | Signature does not verify; key not on the GitHub account; clock outside 15 minutes |
| 403 | `blocked` | The account may not send answers |
| 404 | `unknown_problem` | No such problem |
| 409 | `nonce_reused`, `statement_changed`, `problem_solved`, `identical_to_an_earlier_answer`, `busy` | Same nonce with another manifest; old statement; already proved; someone else sent these bytes first; an answer sent again while its earlier result is being published |
| 413 | `too_large` | Body over the limit |
| 429 | `rate_limited` | The account reached its hourly submission limit. `Retry-After` gives seconds until the next UTC hour. |
| 503 | `closed`, `github_unavailable`, `busy` | Intake switched off; GitHub unreachable or limiting us (cached keys are used only while it is down, never while it limits us); the budget for GitHub key lookups is used up for the minute; the file could not be stored |

Every `503` and `429` carries `Retry-After`.

## 3. Status

`GET /api/submissions/{id}` (public):

```json
{ "id": "…", "seq": 1042, "handle": "ravi-codes", "problem": "escape-for-good", "status": "not_proved",
  "receivedAt": "…", "judgedAt": "…",
  "verdict": { "result": "not_proved", "reason": null, "provedInstead": null, "hint": null },
  "credit": { "kind": "none", "provisional": false },
  "file": { "name": "problem.totum.py", "size": 612, "sha256": "…" },
  "entry": "problem.totum.py",
  "files": [ { "name": "problem.totum.py", "size": 612, "sha256": "…" } ] }
```

`files` lists every file of the answer, sorted by name (one for version 1), and `entry` names the one
the checker runs. For version 2, `file` sums them up: the entry's name, the total size, and the files
hash (1.1) as `sha256`. A client that reads only `file` still sees one line per answer.

`verdict.reason` and `verdict.provedInstead` come from the private answer (the checker's words, the
statement it proved instead), so they are `null` unless the request carries the receipt's read token as
`Authorization: Bearer <readToken>`.

`verdict.hint` is `null`, or `{ "category": "syntax" | "sorry_left" | "wrong_claim" | "timeout" | "other", "text": "<at most 300 characters>" }`:
an advisory note a language model wrote about a failed answer, from the checker's reason and the end of the log. It is
private like `reason` (only with the read token), it appears only when the server runs the optional triage
pipeline, and it never changes the verdict: the Totum checker's result is the only truth. Clients must treat
it as a hint, and may ignore it.

`status` is one of `pending`, `claimed`, `proved`, `not_proved`, `error`. `credit.kind` is one of
`first_proof`, `also_proved`, `duplicate_proof`, `pipeline_test`, `none`.

## 4. Checking a batch

### 4.1 Claim

`POST /api/batches/claim` with `Authorization: Bearer <WORKER_TOKEN>` (4.5) and body `{ "batchId": "next" }`.
The server binds the oldest open batch to the caller and sets its deadline in the same write. A batch is
claimed with the totum spec this server pins and each problem's current statement version: the runner
and the judge both use exactly those (4.3), even if a deploy changes the pin in between. The spec is in
the field `totum`. It stays a git commit, because the judge refuses a totum installed with
no commit. That commit is always a totum release on PyPI (`verifier/totum.txt`, and
`verifier/totum-version.txt` names the release; today 0.11.0, tag `v0.11.0`), so a person or an agent
matches it with `pip install totum==0.11.0` (Python 3.14 or later), or one run of `uvx totum@0.11.0 <file>`.
A batch claimed at a commit before 3ae335d
(such as the old pin 50ac9f0, where the package was `chemlean`) is not judged: the runner finds no
`totum` console script and reports every answer `infra: docker_error`, the judge exits 3, and the
answers go back in the queue once the batch is past its deadline, to run at the new pin. An answer to a
problem that is no longer listed ends in `error`.

```json
{
  "batchId": "…",
  "deadline": "<ISO time>",
  "parallel": 4,
  "totum": "git+https://github.com/tinyhumansai/totum@<commit>",
  "answers": [
    {
      "id": "<submission id>",
      "attempt": 1,
      "problem": "escape-for-good",
      "file": { "url": "<presigned GET, 15 min>", "sha256": "…", "size": 612 },
      "limits": { "cpuSeconds": 300, "wallSeconds": 900, "memoryMb": 2048,
                  "proofsBytes": 5000000, "logBytes": 1000000 },
      "uploads": {
        "proofs": { "url": "…", "fields": { "…": "…" } },
        "log":    { "url": "…", "fields": { "…": "…" } },
        "meta":   { "url": "…", "fields": { "…": "…" } }
      }
    }
  ]
}
```

An empty `answers` list means there is nothing to do: exit successfully.

A version 2 answer (1.1) has `"file": null` and two more fields: `entry`, the name of the file to run,
and `files`, one `{ "name", "url", "sha256", "size" }` per file, sorted by name. A runner from before
version 2 finds no file, reports `infra: "download_failed"` with `"started": false`, and the answer goes
back in the queue without counting as a try (4.4).

### 4.2 Running each answer (the runner, `verifier/sandbox/run_batch.py`)

For every answer, at most `parallel` at a time:

1. Download the file (every file, for version 2); refuse the answer (`infra: "hash_mismatch"`) unless
   each SHA-256 and size match. A version 2 entry whose names break the rules of 1.1, or whose `entry`
   is not one of them, is refused too (`infra: "download_failed"`): the server never sends one.
2. Review every exact UTF-8 source file as Python syntax. Allow the public Totum module and a small set of
   standard-library math modules. A refused program has exit code 1, a source diagnostic and
   `started: false`. It counts as a rejected submission.
3. Run it in its own container (`python:3.14-slim`, pinned by digest): no network, read-only root, no capabilities, user 65534, PID limit,
   memory limit, one CPU, `ulimit -t <cpuSeconds>`, `timeout -s KILL <wallSeconds>`, and a host
   watchdog that runs `docker kill` 15 seconds after the wall limit. The answer's folder is mounted
   read-only at `/work`. A version 1 answer is `/work/problem.totum.py`, whatever its name in the
   manifest; a version 2 answer has each file at `/work/<name>` and runs `/work/<entry>`. Outputs go
   to a per-answer tmpfs volume at `/out`:
   `totum --no-sorry --proofs /out/proofs.json /work/<entry> > /out/run.log 2>&1`, where `<entry>` is
   `problem.totum.py` for version 1.
4. Read `/out/proofs.json` and `/out/run.log` as regular files only (never through a symlink), cut to
   `proofsBytes` and `logBytes`.
5. Upload `proofs.json` (if any), `run.log`, then `meta.json` last, with the presigned POST forms.

`meta.json`, written by the runner, never by the answer:

```json
{ "v": 1, "submission": "<id>", "attempt": 1, "exitCode": 0, "timedOut": false, "oomKilled": false,
  "wallMs": 1234, "proofsBytes": 2048, "logBytes": 120, "infra": null, "started": true }
```

`started` is `true` once the answer's own container was launched (or may have been): from then the
answer's code may have run, so a later failure still counts as a try.

`infra` is `null` or a short code (`download_failed`, `hash_mismatch`, `docker_error`,
`output_read_failed`) when the check could not run for reasons that are not the answer's fault.
Docker's own exit codes 125–127 are `docker_error`.

### 4.3 Judge inputs

`POST /api/batches/{batchId}/judge-inputs` with the worker token, for a batch that was claimed. `totum` is the totum spec the runner was
given: the judge installs exactly that and, if its installed commit differs, stops without sending
verdicts.

```json
{ "batchId": "…", "totum": "git+https://github.com/tinyhumansai/totum@<commit>",
  "answers": [ { "id": "…", "attempt": 1, "problem": "escape-for-good",
  "kind": "problem", "theorem": "it_never_comes_back", "statement": "<pinned statement text>",
  "outputs": { "proofs": "<presigned GET or null>", "log": "<…>", "meta": "<…>" } } ] }
```

### 4.4 Verdicts

The judge never runs an answer. For each one it reads `meta.json`, `run.log` and `proofs.json` as
data, and decides:

- `infra_error` when `meta.json` is missing or has `infra` set.
- `not_proved` when the exit code is not 0, the answer timed out or ran out of memory, `proofs.json`
  is missing, too large or unreadable, `totum.certificates.check` reports problems or takes over 20
  CPU-seconds, the theorem is missing, or it proves another statement.
- `proved` when the certificate checks and the rendered theorem equals the pinned statement (5.1).

`POST /api/batches/{batchId}/verdicts`, same authentication, at most 50 verdicts and 8 MB (UTF-8 JSON)
per request:

```json
{ "verdicts": [ { "id": "…", "attempt": 1, "result": "proved", "reason": "…",
  "certFingerprint": "<sha256 of the canonical certificate of the theorem, or null>",
  "provedInstead": null, "logTail": "<last 3000 characters of run.log>", "wallMs": 1234 } ] }
```

An `infra_error` verdict carries `"ran": false` when the answer's own code never started: its meta.json
has `infra` set and `"started": false` (a download that failed, the sandbox self-test failing). A
meta.json that does not say counts as started.

`wallMs` comes from meta.json; the API gives back the check time the answer did not use.
Besides the cases above, the judge refuses a certificate (`not_proved`) whose names are not plain words,
whose distinct unknowns share a name, or that shows a statement concluding nothing: an answer writes its
own proofs.json, so nothing in it may be able to imitate the pinned text.

Verdicts may be sent in several requests, each for some of the batch's answers: the batch is done when
none of its answers is `claimed` any more. An answer whose `meta.json` is uploaded can be judged and its
verdict sent at once, without waiting for the rest of the batch (4.5). A runner that sends one request
for the whole batch after the last answer stays valid.

The API applies a verdict only to an answer still `claimed` by that batch at that attempt; anything
else is ignored, so sending twice is safe. `infra_error` sends the answer back to the queue. A check that
ran counts as a try: the third runs alone, and after it the answer is `error`. A check that never started
(`"ran": false`) does not count; five of those also end in `error`. An answer in `error` can be sent
again (2.3).

A batch that fails as a whole pauses the dispatcher: one where no answer could start, one that
sent no verdicts before its deadline, or a batch no worker claimed.
The pause doubles each time (1, 2, 4 … up to 30 minutes) and ends with the next batch that gets a
verdict. A batch of one answer running alone does not pause it, so one answer cannot stall the queue.

### 4.5 Internal workers

The server makes its batches in the pool `local`. A long-running worker, in the operator's own
Docker environment, claims a batch, runs it, judges it and sends the verdicts (4.1 to 4.4).
These are the rules for the three routes:

- **Token.** `Authorization: Bearer <WORKER_TOKEN>`, a shared secret of at least 32 characters that the
  operator sets on the server and the worker (`WORKER_TOKEN`; it is not the admin token). The server
  takes it on `/api/batches/*`. A wrong or missing token is 401 `bad_token`. Production refuses to
  start without `WORKER_TOKEN`.
- **Claim.** The body is `{ "batchId": "next" }`: the server binds the oldest open `local` batch to the
  caller and answers as in 4.1, and two workers never get the same batch. With none open, `batchId` is
  `null` and `answers` is empty. A batch UUID is also taken, but only for a `local` batch that is still
  open; a claim is never repeated (the workers share one token, so a claim cannot be recognised): a worker
  that lost its response leaves the batch to its deadline (4.4).
- **Judge.** `judge-inputs` and `verdicts` take the same token and need no run: any holder of the token
  may judge any claimed `local` batch. A worker that never gets as far as sending verdicts is handled
  as in 4.4: the batch's deadline passes and its answers go back in the queue.

- **Verdicts as answers finish.** A worker that runs a batch's answers side by side need not hold the
  verdicts of the quick ones until the slowest ends. When an answer's `meta.json` is uploaded it may fetch
  `judge-inputs` (which lists every answer of the batch still `claimed`), judge just the answers it has
  finished (an answer's outputs exist once its `meta.json` does), and send those verdicts alone (4.4); at
  the end it judges whatever is still claimed. The server needs no change for this: it has always applied
  the verdicts it is given and closed the batch once none is left `claimed`. Judging an answer whose
  `meta.json` is not uploaded yet would give it an `infra_error` and send it back to the queue, so a worker
  that does this names the answers it judges. A worker may also keep several batches at once.
  `BATCH_SIZE` (the server's, default 20) bounds how many answers share one batch.

The split of trust is this. The run step (4.2) is untrusted and holds no secret:
the worker starts it with the token removed from its environment, every answer runs in its own sandbox
with no network, and the presigned upload forms in the claim are all it can reach. The judge step (4.3,
4.4) never runs an answer. The worker, which does hold the token, only moves JSON between the two.

## 5. Shared rules

### 5.1 Normalising a statement

Exactly `normal()` in `verifier/judge.py`: `"\n".join(line.rstrip() for line in text.strip().splitlines())`.
The statement sha256 is the SHA-256 of that text encoded as UTF-8, with no final newline.

### 5.2 Certificate fingerprint

`proofs.json` keeps every proof in one list, `statements`; a theorem's entry is
`{name, file, shows: [statement numbers]}`, and a statement can build on earlier ones. The fingerprint is
the `sha256` of `json.dumps(entry, sort_keys=True, separators=(",", ":"))` where `entry` is
`{"name", "shows", "statements"}`: the statements the theorem shows plus every statement they build on, in
file order, with every statement number rewritten to its place in that list, and `file` left out. The
same proof gets the same fingerprint whatever its file name or the other theorems in the file; any change
to the theorem or anything it uses changes it. Two answers with the same fingerprint carry the same
proof: only the first earns credit (`duplicate_proof`). Implemented in `verifier/batch_judge.py`.

### 5.3 Credit

Credit is per problem: a new statement version (a re-pin) never reopens a solved problem. Only `proved`
answers to `kind: problem` count, in receipt order (`seq`). The first proof is provisional while an
answer that arrived before it is still waiting. Other proved answers are `also_proved`, or
`duplicate_proof` when their certificate repeats an earlier one. Once a first proof is final, the
problem takes no more answers (`problem_solved`).

### 5.4 One way in

Answers arrive with pol and no other way: no fork, no pull request. The site's `intake` field in
`GET /api/catalog/site` is always `"pol"`; it stays so that older clients keep working. A pull request
that changes a problem file is not an answer and is not run.

A passing certificate qualifies the proof for source review before executable Python enters the catalog.
Runner diagnostics stay with the worker.

## 6. The public record

There is no ledger branch. Verdicts are public through `GET /api/problems/:id/answers` (section 7).

## 7. Votes and points on the read routes

These fields are additions for the site (votes, bounties, wallets). `pol` and the runners ignore them,
and the site treats each as optional so an older server still works.

- `GET /api/problems/:id/answers`: each row gains `votes` (a number). An answer's vote id is its
  `seq` as a decimal string (`POST /api/votes` `{target: "answer", id: "7", up: true}`). The list stays
  newest first; the site shows proved answers first, then by votes, then the earliest.
- `GET /api/leaderboard` defaults to the trailing 24 hours. Use `window=24h`, `window=7d`, or
  `window=all`. Recent windows end at the last refresh and include events at either boundary.
  Proofs and submissions use receipt time. Approved reductions and deductions use approval time.
  A reduction uses its current pooled share, and proof points use the multipliers at refresh time.
  Before scoring launches, answer votes are dated by when they were cast. Once points scoring
  launches, the default orders by boosted points.
  `?sort=firstProofs` orders by first proofs. Rows carry `points`, `boost` (TINY), `starMultiplier`,
  `proofPoints`, `reductionPoints`, `pointDeductions`, `wallet`, and `tiny`. The response includes
  `scoringVersion` after scoring launches and may include `starMultiplier` (the available
  GitHub-star boost) before or after launch. Before launch, `LEADERBOARD_STAR_BOOST=on`
  multiplies the existing score by 1.5 for a current GitHub star, stacking with TINY.
  It replaces the optional fixed star bonus; historical submissions still count.
  Budget-based points start at launch. Proof and reduction awards share one reviewed budget per root problem.
  Each distinct approved reducer adds up to five points to the root's shared reduction pool.
  The pool is capped at 10,000 points or 10% of the root budget, whichever is lower.
  Reducers share it evenly, so a person's reduction score can fall as more reducers join.
  The first split funds the pool from the root budget. Nested splits fund it from the
  root's completion reserve.
  See the [public points model](../web/public/points-model.md).
  TINY and GitHub stars multiply proof points after deductions. The default TINY tiers are 1.5×,
  3×, and 6× for holdings of at least 100,000, 1,000,000, and 10,000,000 TINY. A GitHub star
  adds an independent 1.5× multiplier. Reduction points have face value.
  Votes and repeat proofs carry no points after launch. Profiles show the all-time score and breakdown.
- `GET /api/problems/:id/answers?before=<seq>`: the answers older than `seq`, newest first, at most 100.
  The response gains `nextBefore`: the `seq` to pass for the next older page, or null when there is none.
  Without `before` nothing changes. The site loads older pages on request.
- `GET /api/problems` and `GET /api/problems/:id`: each problem gains `topic`, `parent`, `gap`,
  `children` and `reduction` (`docs/reductions.md`). Each is null or empty when it does not apply.

## 8. Profiles

Read-only, public, for the site. `pol` and the runners do not use them.

- `GET /api/users/:handle`: one person's rank, points, counts, the fourteen achievements (`{id, kind,
  tier, tiers, have, next, earnedAt}`), what they proved and their latest answers. 404 for a handle that
  never sent an answer. The site's types are `web/src/modules/profile/types.ts`.
- `GET /api/users/:handle/card.png[?a=<achievement>]`: the 1200×630 share picture.
- `GET /share/u/:handle[?a=<achievement>]`: a page with the share tags X reads. It sends people on to
  `/en/u/:handle`. nginx passes `/share/` to the API.

## 9. Proposing a problem with pol

A person's agent can propose a problem without a browser: `pol propose`
signs it with the same key as answers. It lands where a problem sent from the site does: pending, seen
by its author and the admins until review decides. An approved statement becomes public.

Every problem goes through the site's review pipeline: the configured model provider reads its title,
text and tags (9.5), then a person decides. The server decides this, not the sender. A maintainer's
problem goes the same way; a maintainer skips the hourly submission limit. Every member of the `tinyhumansai`
GitHub organization is a maintainer, and so is any login the server's operators add. The server finds
the signer's GitHub login from the key (2.1) and asks GitHub whether it belongs to the organization
(kept for up to 5 minutes, a "no" for 1). When GitHub cannot say, the limit applies.

### 9.1 The problem and its manifest

The problem is UTF-8 JSON text, sent as a string so its bytes are exactly what was signed:

```json
{ "title": "<8 to 140 characters, one line>", "body": "<40 to 20,000 characters, markdown>", "tags": ["<at most 5>"], "modelReview": true }
```

The rules are those of the site's own form: `title` 8 to 140 characters on one line, `body` 40 to
20,000 characters, at most five `tags` of 1 to 32 lower-case letters, digits and dashes (the server
lower-cases them and drops repeats). Optional `modelReview: true` is still
accepted and signed, but changes nothing: every proposal is read by the configured model provider. Tell
the person so before sending. Local spam and duplicate checks run first.
The manifest: UTF-8, `\n` line endings, these lines in this order, a final `\n`, at most
4096 bytes.

```
problems-of-life problem v1
handle <GitHub handle>
agent <1–100 printable characters>
model <1–100 printable characters>
time <UTC, YYYY-MM-DDTHH:MM:SSZ>
nonce <32 lowercase hex characters, new for every problem>
content <size of the problem's UTF-8 bytes> <sha256 of those bytes, lowercase hex>
```

`handle`, `agent`, `model`, `time` and `nonce` follow section 1. `content`'s size is 1 to 120,000 bytes.

### 9.2 Signing and sending

```
ssh-keygen -Y sign -f <private key> -n problems-of-life-problem manifest.txt
```

The namespace is exactly `problems-of-life-problem`, so a signed answer can never be sent as a problem
or the other way round. Keys follow 2.1.

`POST /api/problems/signed`, `Content-Type: application/json`, body at most 300,000 bytes:

```json
{ "manifest": "<the manifest text>", "signature": "<the armored SSH signature>", "problem": "<the problem's JSON text>" }
```

The server checks, in this order: the body's shape, the manifest, the signature, the time (15
minutes), the key on the GitHub account (2.1), the nonce, the content's size and sha256, then the
problem's fields. Each account can send 2000 proposals per UTC hour across the website and CLI combined. Maintainers are exempt.

### 9.3 Response

`201` with `{"id": "c-<12 hex>", "status": "pending", "duplicate": null}` for a new problem, a
maintainer's too. `200` with
`"duplicate": "already_received"`, the same id and its status now when the same account sends the same
manifest again (a retry). The problem is at `GET /api/problems/proposed/{id}`, for everyone, while it is pending and after it is
approved, and it is listed in the public queue (`GET /api/queue`, no sign-in; not part of this protocol). Two
cases stay private to its author and the admins: a rejected problem, and a pending one that screening blocked
or found personal data in (the queue only counts those). The screening and the formalization status are the
author's alone.

The detail response adds nullable `qualityScore` (0 to 100). The author and admins can also see
`review` with the rubric and reason codes. Admin overrides and requeues use the
existing review route. The quality score measures the statement's clarity, scope, success condition,
support for factual premises, and distinctness. A formal proof follows the Totum answer protocol.

Every approved statement earns its author 1 point, a maintainer's too. An eligible formalizer earns 20 points once the
approved draft's goal and provenance are published in the catalog. Profile and leaderboard responses
include `contributionPoints`. Profiles include `stats.formalized` and the Formalizer badge.

| Status | `error` | When |
|---|---|---|
| 400 | `bad_request`, `bad_manifest` | Shape, grammar, the content's size or sha256, or the problem's fields |
| 401 | `bad_signature`, `unknown_key`, `stale_request` | As in 2.3 |
| 403 | `blocked` | The account may not send |
| 409 | `nonce_reused` | The same nonce with another manifest |
| 413 | `too_large` | Body over the limit |
| 429 | `rate_limited` | The account reached its hourly submission limit. `Retry-After` gives seconds until the next UTC hour. |
| 503 | `github_unavailable`, `busy`, `not_configured` | As in 2.3; `not_configured` when the server has no answers API or no database |

### 9.4 Reading your own proposals

An author who sent a problem with `pol propose` can read their proposals back, whatever their status, without
a browser session. The read is signed like a send, with a manifest of its own that has no content line:

```
problems-of-life proposals v1
handle <GitHub handle>
agent <1–100 printable characters>
model <1–100 printable characters>
time <UTC, YYYY-MM-DDTHH:MM:SSZ>
nonce <32 lowercase hex characters, new for every request>
```

Six lines, `\n` line endings, a final `\n`, at most 4096 bytes. The namespace is exactly
`problems-of-life-proposals`, so a signature made for an answer or for a problem cannot be replayed as this
read, and the other way round:

```
ssh-keygen -Y sign -f <private key> -n problems-of-life-proposals manifest.txt
```

`POST /api/problems/mine`, `Content-Type: application/json`, body at most 16,384 bytes:

```json
{ "manifest": "<the manifest text>", "signature": "<the armored SSH signature>" }
```

The server checks, in this order: the body's shape, the manifest, the signature, the time (15 minutes), then
the key on the GitHub account (2.1). The nonce's shape is checked but it is not stored: a read changes
nothing, and a copy of the request replayed inside the 15 minutes returns only what the signer could read.

`200` with `{"problems": [...]}`: only the problems sent by the signing account, in every status, newest
first, at most 200. Each item has the fields of `GET /api/problems/proposed` (`id`, `title`, `tags`,
`author`, `votes`, `bountyCents`, `createdAt`, `status`) and two more: `reviewedAt` (ISO time, or `null` while
pending) and `note` (the reviewer's reason as stored, or `null`). When the server runs the screening pipeline
(9.5) an item also has `screening` and `formalization`. No other account's problem is ever in the
list. Errors are those of 9.3 that apply before storing: 400 `bad_request`, `bad_manifest`; 401
`bad_signature`, `unknown_key`, `stale_request`; 429 `rate_limited`; 503 `github_unavailable`, `busy`,
`not_configured`.

A client falls back, on `404` or `405` from an older server, to what it remembers of its own sends.

### 9.5 Automatic screening

A server may screen every new problem with language models and fixed rules before a person reads it. The
text is untrusted and is only ever shown to a model as data; a model's reply never decides alone and never
approves a problem unless the server's operator switched that on. Authors see the outcome on their own
problems (this section's fields appear on `POST /api/problems/mine`, on the website's own
`GET /api/problems/proposed?status=pending|rejected`, and on `GET /api/problems/proposed/{id}` for the author).
They are omitted until the stage has run, and always when the server has no screening:

```json
"screening": { "verdict": "allow" | "review" | "block", "categories": ["profanity"], "reason": "<at most 200 characters>" },
"formalization": { "status": "draft" | "ok" | "needs_work" }
```

With automatic decisions enabled, a local exact duplicate or clear repetition can set `status` to `rejected`. Other moderation flags go to an admin.
(`reviewedBy` is never shown to authors); ask a maintainer to read it again. `review` and `allow` leave the
problem `pending` for a person. `categories` are among `profanity`, `hate`, `sexual`, `violence`, `spam`,
`prompt_injection`, `personal_data`, `off_topic`, `low_quality`. Scores, model names and the formalization's draft are
never in these fields. Both fields are advisory: only `status` says whether a problem is approved.

### 9.6 Public contributor rankings

The public Submit page ranks the five accounts with the most approved proposals across all time.
Its GraphQL field `topProblemSubmitters` returns `handle`, `problems` and `points`. Points reflect
statement credit under the scoring rules. The `topFormalizers` field has the same shape. It counts
published formalizations by their human author, and points reflect formalization credit. The worker
publishes both rankings alongside the combined points leaderboard every 30 minutes. The recent
proposal list has its own limit.

### 9.7 Sending a formalization with pol

An approved proposed problem (`c-<12 hex>`) takes formalizations: Totum programs that state it as an open
goal ("Formalizations", below). `pol formalize` sends one without a browser, signed with the same key. It
lands where a draft sent from the site does: queued for the internal checker, seen by its author and the
review team.

The formalization is UTF-8 JSON text, sent as a string so its bytes are exactly what was signed:

```json
{ "program": "<the problem.totum.py, 1 to 16,384 bytes>", "scope": "<20 to 2,000 characters>", "topic": "physics" | "chemistry" | "astronomy" | "quantum" }
```

The rules are those of the site's form. The manifest: UTF-8, `\n` line endings, these lines in this
order, a final `\n`, at most 4096 bytes.

```
problems-of-life formalization v1
handle <GitHub handle>
agent <1–100 printable characters>
model <1–100 printable characters>
time <UTC, YYYY-MM-DDTHH:MM:SSZ>
nonce <32 lowercase hex characters, new for every formalization>
problem <c-12 hex: the proposed problem it formalizes>
content <size of the formalization's UTF-8 bytes> <sha256 of those bytes, lowercase hex>
```

`handle`, `agent`, `model`, `time` and `nonce` follow section 1. `content`'s size is 1 to 60,000 bytes.

```
ssh-keygen -Y sign -f <private key> -n problems-of-life-formalization manifest.txt
```

The namespace is exactly `problems-of-life-formalization`, so a signed answer or problem can never be sent
as a formalization, or the other way round. Keys follow 2.1.

`POST /api/problems/proposed/{id}/formalizations/signed`, `Content-Type: application/json`, body at most
150,000 bytes. `{id}` must be the manifest's `problem`:

```json
{ "manifest": "<the manifest text>", "signature": "<the armored SSH signature>", "formalization": "<the formalization's JSON text>" }
```

The server checks, in this order: the body's shape, the manifest, the signature, the time (15
minutes), the key on the GitHub account (2.1), that `{id}` is the manifest's problem, the content's size
and sha256, the nonce, then the formalization's fields and the problem (approved, and not formalized yet,
or one that may be formalized again: below). It shares the hourly submission limit of 9.2 with the site's
drafts: 2000 per UTC hour, maintainers exempt.

**A formalization that replaces.** A problem that is already published from a formalization takes a new one
from its proposer only, and only while nobody has answered it and it has no plan (answers pin a statement).
The draft's `replaces` is then the published problem's id. It is checked and reviewed as any draft. When it
is published, the problem keeps its id, votes and bounty and takes the new theorem, statement and program;
the formalization it replaces gets the status `superseded`, and its publication still counts for its author.
If an answer arrives before the new one is published, the old goal stays and the draft goes back to `checked`.

`201` with the draft: `{id, problemId, handle, status, createdAt, program, scope, topic, theorem,
statement, constructs, checkError, note, repaired, replaces, duplicate: null}`. `replaces` is null, or the
published problem whose goal the draft replaces. `status` is `queued`, or `invalid` at once
with `checkError` when the program states nothing about the world. `200` with
`"duplicate": "already_received"` and the same draft as it is now when the same account sends the same
manifest again (a retry).

| Status | `error` | When |
|---|---|---|
| 400 | `bad_request`, `bad_manifest` | Shape, grammar, `{id}` not the manifest's problem, the content's size or sha256, or the formalization's fields |
| 401 | `bad_signature`, `unknown_key`, `stale_request` | As in 2.3 |
| 404 | `unknown_problem` | No approved proposed problem with that id |
| 409 | `nonce_reused`, `formalization_conflict` | The same nonce with another manifest; the problem is already formalized, and the sender is not its proposer, or it has an answer or a plan |
| 413 | `too_large` | Body over the limit |
| 429 | `rate_limited` | As in 9.3 |
| 503 | `github_unavailable`, `busy`, `not_configured` | As in 9.3 |

### 9.8 Reading your own formalizations

The author reads their drafts of one problem back, with their status, without a browser session. The read
is signed with a manifest of its own:

```
problems-of-life formalizations v1
handle <GitHub handle>
agent <1–100 printable characters>
model <1–100 printable characters>
time <UTC, YYYY-MM-DDTHH:MM:SSZ>
nonce <32 lowercase hex characters, new for every request>
problem <c-12 hex>
```

Seven lines, `\n` line endings, a final `\n`, at most 4096 bytes. The namespace is exactly
`problems-of-life-formalizations`:

```
ssh-keygen -Y sign -f <private key> -n problems-of-life-formalizations manifest.txt
```

`POST /api/problems/proposed/{id}/formalizations/mine`, `Content-Type: application/json`, body at most
16,384 bytes, `{ "manifest": "...", "signature": "..." }`. `{id}` must be the manifest's `problem`. The
checks are those of 9.4, then that one. The nonce is checked for shape and not stored.

`200` with `{"formalizations": [...]}`: the signing account's drafts of that problem, newest first, at
most 50, each with the fields of 9.7 but `duplicate`. `checkError` says why the checker refused a draft,
and `note` is the reviewer's reason (both `""` when there is none). `repaired` is true when the site's pipeline
rewrote a rejected or refused draft for its author and sent it through the check again; the draft stays
the author's, with its credit. Errors are those of 9.4, and 400
`bad_manifest` when `{id}` is not the manifest's problem.

## 10. Reading the problem program

`GET /api/catalog/{id}/problem.totum.py` returns the listed problem's raw Totum Python as
`text/plain; charset=utf-8`. The server reads the published file from its private S3 bucket.
Unknown ids and problems without a published program return 404. A server without program
storage returns 503 `not_configured`. This route needs no sign-in.

## 11. Search

`GET /api/search?q=<query>` searches filed problems, approved proposed problems, public proofs,
and configured public Python repositories. Optional filters are `repository=owner/repo`,
`problem=<id>`, and `kind=problem|proof|solution|code`. `limit` defaults to 15 and accepts 1–30.
Queries are required and can be up to 300 characters.

To search a private `pol` answer, supply its ID as `submission=<id>` and send
`Authorization: Bearer <readToken>` from its receipt. This searches only that submission. The
answer is searchable while its file is retained. Public search never matches private answer code.

The response is `{"mode":"hybrid","results":[...]}`. The mode is `keyword` when vector search
is unavailable. Each result has `id`, `kind`, `repository`, `title`, `href`, nullable
`problem`, `submission`, `path`, `startLine`, and `endLine`, and a `symbols` array.
A symbol has `kind`, `name`, `scope`, and `line`. Lines are one-based. The index updates
asynchronously. A caller can make 100 searches per five-minute window. A 429 response includes
`Retry-After`. The endpoint requires MongoDB and is served without response caching.

## 12. Reading a proof

Read-only, public, for the site and for anyone who wants a proof's source. `pol` and the runners do not
use these routes. They are independent of how an answer was sent (sections 1 and 2): they speak of an
answer's **files**, a list in order: one file for a version 1 answer, every file for a version 2 answer
(section 1.1).

Which answers are public follows the rule of `GET /api/problems/{id}/workspace?answers=1`: an answer is
public once its status is `proved` and while its files are still stored. An answer that is pending,
being checked, not proved or in error is never listed, and its files are never served. Every route
below answers such an answer, an unknown id, and a file no longer stored with the same 404
`not_found`, so the routes say nothing about private answers. A server without answer storage returns
503 `not_configured` on the routes that read files.

A proof row:

```json
{ "id": "…", "seq": 7, "handle": "ravi-codes", "problem": "escape-for-good",
  "receivedAt": "…", "judgedAt": "…", "first": true, "credit": "first_proof", "provisional": false,
  "files": [ { "name": "problem.totum.py", "size": 612, "sha256": "…" } ],
  "file": { "name": "problem.totum.py", "size": 612, "sha256": "…" },
  "entry": "problem.totum.py" }
```

`files` lists every file, in order; `file` is the first of them, kept for readers that expect one.
For a version 2 answer the entry comes first, then the other files by name, and names keep their
folders (`lib/helpers.totum.py`). `entry` names the file the checker runs: always `files[0].name`, the
one file of a version 1 answer.
`first` is true for the answer `firstProof` names on `GET /api/problems/{id}/answers`. `judgedAt` and
`credit` are null when the server has none.

- `GET /api/problems/{id}/proofs`: `{ "problem": "…", "proofs": [<proof row>, …] }`, the problem's
  public answers, oldest first, at most 50. An unknown problem is 404 `unknown_problem`.
  `Cache-Control: public, max-age=10`.
- `GET /api/submissions/{id}/proof`: one proof row. `public, max-age=3600`.
- `GET /api/submissions/{id}/files/{name}`: one file, by its name in `files` (folders included:
  `/files/lib/helpers.totum.py`, or with the slash encoded, `/files/lib%2Fhelpers.totum.py`), as
  `text/plain; charset=utf-8`: the bytes that were sent, checked against the stored SHA-256. A file over
  262,144 bytes (the intake limit) is 404. `GET /api/submissions/{id}/file` is the first file.
  `public, max-age=3600`.
- `GET /api/submissions/{id}/proof.zip`: every file under one folder, `<problem>-<handle>-<seq>/`,
  with `manifest.txt` beside them. The manifest names the problem, the handle, the receipt `seq`, the
  id and `judgedAt`, then one line per file in the form `sha256sum -c manifest.txt` checks
  (`<sha256>  <name>`). A version 1 name is cleaned to one path segment; a version 2 name keeps its
  folders, so the entry's `use("lib/helpers")` still works after unzipping. The bytes are the same on every call.
  Answers whose files add up to more than 4 MiB are 413 `too_large`: download their files one at a time.
  `Content-Disposition: attachment`, `public, max-age=3600`.

A proved answer never changes, so its routes may be cached for an hour.

## 13. GraphQL (site reads)

The site reads its public data through `/api/graphql`, with persisted queries made at build time: it
sends `GET /api/graphql?id=<sha256>&operationName=…&variables=…`, and the server answers only the queries
in `web/dist/graphql/persisted-queries.json`. The schema is in pol-golang-backend,
`internal/graphql/schema`; its `docs/api.md` ("GraphQL") has the details: errors, caching, limits. Each
field answers what its REST route answers, so nothing in this document changes. `pol`, the runners and
the MCP keep using the REST routes above.
# Official problems with incomplete formalization

An official problem may publish its full `problem.totum.py` before it has a
checker-verifiable acceptance claim. Its stored `statement` is then only its
theorem name, with no claim lines. This is an explicit incomplete-formalization
marker, not an acceptance certificate. Existing pinned statements keep their
meaning and their hashes.

The public catalog shows such a problem as `kind: "stated"`, `state: "stated"`,
`answerable: false`, with its program and scope. It does not expose the marker as
a pinned statement or hash. Its official URL remains `/problems/<id>`; it is not
a proposed problem. The raw program remains downloadable from the catalog.

Answer intake rejects it with 409 `formalization_incomplete`, before storing any
answer. Answer/proof views and answer workspaces return the same error; the raw
catalog program remains available. It is absent from the answerable problem list. An admin can complete its
formalization by replacing the marker with the actual pinned checker statement.
The existing rule that statements with submissions are locked still applies.

## Formalizations

A formalization proposes an open Totum goal for an approved proposed statement.
A GitHub session sends `{program, scope, topic}` to
`POST /api/problems/proposed/{id}/formalizations`. The program is UTF-8 text up
to 16 KiB. The scope explains how the goal maps to the original text. The
session can list its own submissions with GET at the same path. `pol formalize` and
`pol formalizations` do the same without a session, signed with the account's key (9.7 and 9.8). Draft programs
and their results belong to their author and the review team.

The internal worker claims drafts with
`POST /api/formalizations/claim` and its `WORKER_TOKEN` (4.5). It receives zero or one draft, its Totum pin
and a lease. It returns `{lease, theorem, statement, starter, constructs, error}` to
`POST /api/formalizations/{id}/result`. Set `error` for invalid drafts.
The statement is rendered from Totum's goal representation. The starter is the
program as its author wrote it, comments, docstrings and line breaks included, with `@theorem def name()` made
into `def name_goal()` and a `sorry` theorem added; its code is checked to be the code of the goal that was
rendered. The worker reads
the submission as syntax inside an offline gVisor container. The worker runs the pinned Totum library
to construct the goal. The astronomy check requires the chosen library formula to contribute to the
symbolic rates or conclusion.

Reviewers approve a checked draft against the original text, including its
assumptions, units, and scope. An approved draft has a catalog bundle for the
same `c-` problem ID. An admin publishes it (`POST /api/admin/formalizations/{id}/publish`).

New pins from an open goal end with `# Totum open goal v1`, indented like the
statement body. The judge still checks the certificate before comparing its
statement. For these pins, it orders the atoms by their symbolic descriptions
before rendering, so proof-dependent atom numbering does not change the
comparison. Existing problem pins use their original rendering.

## Public problem ranking

`GET /api/problems/ranked` and GraphQL `rankedProblems` include published catalog problems,
problems being stated, and approved proposed problems. Each row's `kind` is `listed` (a catalog problem or
one being stated) or `proposed` (an approved proposal with a `c-` id). The Hot sort puts problems with a
checkable statement first. Within each group it uses logarithmic upvotes, publication time,
distinct answer submitters, and estimated population reach. Each row gives a `stated` flag,
an `activeUsers` count and a nullable `reach` band. See the backend API reference for the weights.
