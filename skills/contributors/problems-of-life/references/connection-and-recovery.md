# Connection and recovery

| What you see | What to do |
|---|---|
| The `problemsoflife` tools are missing | The person runs `uvx --from problemsoflife pol install`, then restarts the agent. `pol doctor` says what is missing. |
| `check_claim` says `could_not_run` | totum 0.11.0 needs Python 3.14. The toolkit runs it with `uvx`; install uv (https://docs.astral.sh/uv/), or set `POL_TOTUM_PYTHON` to a Python that has `pip install totum==0.11.0`. |
| `refused` | The program imports something, opens a file, or uses a dunder. A totum program never needs those: rewrite it. |
| A search says `unavailable` | The site or a source could not be reached. The rest of the results are still good; say which part was missing. |
| `totum_docs` says pages could not be fetched | Offline. Cached pages still work; try again when online. |
| `submit_answer` fails with `unknown_key` | The person's SSH key is not on their GitHub account: `pol setup` explains. |
| `propose_problem` returns `sent: false` | Keep the local draft. For a missing signing key, run `pol setup`. If the API is unavailable, follow the recovery message and check whether the person already has a receipt. |

Never retry a send blindly: `pol` already retries network errors, and the same answer sent again is
recognized as the same answer.
