# Contracts: token launchpad and prediction market

Solana programs in `contracts/`. Both are upcoming: tested, not audited, not deployed. Program ids
are development keys.

## 2026-12-18: what exists

- `problem-token`: one token per problem in a Meteora DAMM v2 pool, liquidity locked for good, mint
  and freeze authority removed, optional prebuy capped at 5% of supply. The pool's 2% fee (Meteora
  keeps 20% of it) is claimed with `claim_fees`, unwrapped to plain SOL and split by `Config`:
  planned 40% treasury, 50% solvers (Merkle proof, `claim_solver`), 10% buyback and burn (a plain
  wallet until a contract exists). Checks: 21 integration tests, 13 property tests, a stateful
  fuzz test, 13 Kani proofs (`contracts/FORMAL.md`). A launch costs about 0.0225 SOL; deploying
  the program costs about 2.53 SOL in rent.
- `prediction-market` (new): yes/no pari-mutuel markets in SOL. 3% fee on each bet, swept by the
  same 40 / 50 / 10 split. A resolver key makes, resolves and voids markets. 13 LiteSVM tests and 7
  property tests. No Kani proofs or fuzz test yet.
- CI: the `contracts` job builds the whole workspace and runs every test, and Kani for
  `problem-token`. Jobs now run only when the files they read change (`.github/scripts/changes.sh`).
- Certora: the open-source prover ran on a server (rules for `claim_solver`, `set_root`,
  `move_lamports` passed; the `claim_fees` rule timed out). The patches were not merged. CI stays
  on Kani.

## Open

- Before mainnet: fresh program keys, an allow-list signer for `launch`, a buyback-and-burn
  contract, an audit, a legal read (token trading and betting on outcomes).
- The market's solvers share is a plain wallet; route it into a problem's Merkle distribution.
- The Go side that builds Merkle roots and proofs is not written.
- The Notion draft page still has the first estimates (0.03 to 0.04 SOL launch, 50/20/20/10 split).
