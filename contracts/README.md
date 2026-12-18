# contracts

### Solana programs for Problems of Life. 

This folder is one Anchor workspace. This repo contains source for a prediction market and a launchpad where the fees from it is used to buyback and burn [`TINY - 2AF7CqwieUjUPALL7icuZtL3X7wENdjUjGBMmfV2pump`](https://pump.fun/coin/2AF7CqwieUjUPALL7icuZtL3X7wENdjUjGBMmfV2pump).

| Program | What it is |
|---|---|
| `problem-token/` | Launches one token per problem into a Meteora DAMM v2 pool and sends the pool's trading fees to the bounty |
| `prediction-market/` | Yes/no markets paid in SOL. A 3% fee on every bet, split like the token fees. See [prediction-market](#prediction-market) |



A new program goes in its own folder next to it, and in the `members` list in `Cargo.toml`.

Nothing here decides who is paid for an answer. That stays with the verifier and the review
process (`docs/answer-protocol.md`). These programs only make a token and move its fees.
Copy about a token follows `docs/brand/2026-12-11-approved-claims.md`: a token is not a claim that
a problem will be solved.

## prediction-market

Both programs are upcoming: they are tested here and neither is deployed. This one is the simple
kind of market, a **pari-mutuel pool**. People bet SOL on Yes or No until the close. After the
resolver says which side won, the winners share the whole pool by what they put in. There is no
price curve and positions cannot be traded.

| Call | Who | What it does |
|---|---|---|
| `init_config` | The admin, once | Sets the resolver, the fee (300 basis points, 3%) and the fee split |
| `set_split`, `set_fee`, `set_resolver` | The admin | Changes those; they apply from then on. The fee is capped at 10% |
| `create_market` | The resolver | Opens a market with an id (it may be a problem's id) and a close time |
| `bet` | Anyone, before the close | Puts at least 0.001 SOL on Yes or No. A bettor may take both sides |
| `resolve` | The resolver, after the close | Says which side won. If nobody bet on that side, the market is voided |
| `void` | The resolver, while open | Calls the market off: every stake comes back |
| `claim` | Each bettor | Pays what they are owed and closes their position (rent back). A loser gets only the rent |
| `sweep_fees` | Anyone | Pays the fees taken so far by the split |

**Fees.** The 3% is taken off each bet when it is placed and kept in the market account, apart
from the pools. `sweep_fees` pays it out, in plain SOL, by the same split as the token fees: 40%
treasury (and the rounding remainder), 50% solvers, 10% buyback and burn, set at `init_config` and
changeable with `set_split`. The solvers' wallet and the buyback wallet are plain wallets for now.
The solvers' share is not yet routed through a problem's Merkle distribution (`problem-token`); that
comes later. A voided market keeps the fees already taken.

**Payout.** A winner is paid `stake * (yes pool + no pool) / winning pool`, rounded down, where each
stake is what was bet after the fee. A winner always gets back at least their stake. Rounding leaves
at most a lamport per winner in the market account. The pools can never pay out more than they hold,
and `sweep_fees` can never touch them (`tests/props.rs`, `tests/market.rs`).

**What it trusts.** The resolver decides what happened, and can resolve wrongly or void a market.
Nothing on chain checks the outcome. Put the resolver key behind the same review as solver payouts.
`create_market` is resolver-only so nobody can open a market under a problem's id first.

**What it does not do.** No odds before the close, no early exit, no liquidity. Not audited. The
program id is a development key. Betting on outcomes is regulated in many places: get the legal read
before it is public. The checks are the property tests (`tests/props.rs`) and 13 LiteSVM tests
(`tests/market.rs`); there are no Kani proofs or fuzz test for this program yet.

```sh
cd contracts
cargo build-sbf                          # target/deploy/prediction_market.so
cargo test -p prediction-market          # needs only the .so above
```

## problem-token

One token per problem, in a Meteora DAMM v2 pool. The pool's trading fees are split between the
launchpad, the problem's solvers and a third wallet. Every item in `src/` has a comment; start with
the module comment at the top of `src/lib.rs`.

### Where things are

| File | What is in it |
|---|---|
| `src/lib.rs` | The program id, the constants and the `#[program]` block; each call hands off to `instructions/` |
| `src/instructions/` | One file per group of calls, each with its handler and accounts: `admin.rs`, `launch.rs`, `claim_fees.rs`, `solvers.rs` |
| `src/state.rs` | The stored accounts and the fee `Split` |
| `src/errors.rs`, `src/events.rs` | The errors the program returns and the events it logs |
| `src/util.rs` | Moving lamports and the share maths |
| `src/damm.rs`, `src/metadata.rs`, `src/merkle.rs` | Hand-built calls to Meteora and Metaplex; the Merkle tree |

### The calls

| Call | Who | What it does |
|---|---|---|
| `init_config` | The admin, once | Sets the root authority, the fee split and the prebuy cap |
| `set_split`, `set_root_authority`, `set_max_prebuy` | The admin | Changes those settings; they apply from then on |
| `launch` | Anyone (see below) | Makes the token and its pool for one problem, in one transaction |
| `claim_fees` | Anyone | Pulls the pool's fees and splits them three ways |
| `set_root` | The root authority | Publishes a Merkle root of what each solver has earned |
| `claim_solver` | Each solver | Takes what they have earned and not yet claimed, with a proof |

### What `launch` makes

1. A mint (6 decimals, 1,000,000,000 supply) and its Metaplex metadata, which is immutable.
2. A DAMM v2 pool of that token against wrapped SOL: single-sided, from a starting price up to
   the top of the range, a flat 2% fee, fees taken in SOL.
3. The whole supply goes into the pool. The program checks that at most 1,000 base units are
   left and burns them. The mint and freeze authorities are then removed.
4. The position NFT is owned by a program address (`launch`, seeded by the problem id). Nobody
   holds its key.
5. **The liquidity is locked for good** with DAMM v2's `permanent_lock_position`. Nobody can ever
   remove it, so the pool can never be drained. We lock rather than burn the NFT because burning
   it would also destroy the right to claim fees.
6. **Optional prebuy.** With `prebuy_lamports > 0` the launcher buys from the new pool in the same
   transaction, at the starting price, so no bot can be ahead. The launcher pays the normal 2% fee.
   The tokens bought may not exceed `max_prebuy_bps` of the supply (500, which is 5%, to start); over
   the cap the whole launch fails and nothing is made. The amount is saved on the launch record.

A launch needs more than the default compute budget. Send a compute budget instruction for
**400,000 units or more** before it (the tests use 600,000).

### Where the fees go

`claim_fees` pulls the position's fees into a temporary wrapped SOL account the `launch` address
owns, **unwraps them to plain SOL** by closing that account, and pays every share in SOL by the split
in `Config`, in basis points that add up to 10,000. The caller's rent for the temporary account is
refunded in the same call.

| Share | Goes to | Default |
|---|---|---|
| `launchpad_bps` | `launchpad_wallet`: the treasury | 40% |
| `solver_bps` | the problem's distribution account (owned by the program), where solvers claim with a Merkle proof | 50% |
| `other_bps` | `other_wallet`: the buyback-and-burn destination | 10% |

The percentages are what we plan to set at `init_config` (4,000 / 5,000 / 1,000); the program has no
built-in default, and the admin can change the split later with `set_split`. The buyback-and-burn
wallet is a plain wallet for now. A contract that buys the token and burns it comes later; until
then, point the wallet at one we control.

A wallet that gets a share must hold enough SOL to be rent-exempt once the share arrives
(about 0.00089 SOL for a plain wallet), or the call fails with `RecipientBelowRent`. Rounding
leftovers (a lamport or two) go to the launchpad. Meteora keeps 20% of the 2% fee first,
so the position earns 1.6% of volume. At 40 / 50 / 10 that is 0.64% of volume to the treasury,
0.8% to solvers and 0.16% to buyback and burn.

### How solvers get paid

The program does not decide who solved a problem. The verifier and the review process do. The
root authority turns their result into a Merkle tree and publishes its root with `set_root`.

* A leaf is `(solver wallet, cumulative lamports earned)`. See `src/merkle.rs`. It is cumulative, so
  the root can be replaced as more fees arrive; `claim_solver` pays `cumulative - already claimed`.
* `set_root(root, allocated_total)`: the total can only go up, and can never exceed the SOL the
  distribution account has received for solvers. So a wrong root can split that SOL unfairly, but
  cannot pay out SOL the account lacks.
* `claim_solver(cumulative, proof)`: the solver signs, the proof is checked against the root, and the
  difference is paid in plain SOL straight to the solver's wallet. The solver pays a little rent
  (about 0.0013 SOL) for their claim record on the first claim.

The `client` feature adds `merkle::build`, which makes a root and the proofs from a list of leaves.
The backend has to build the same tree (sha256, tags `0x00` leaf and `0x01` node, sorted pairs).

### Money

A launch costs about **0.0225 SOL** in rent and fees, measured in `tests/launch.rs` against the real
programs (Dec 2026). Most of it is rent for accounts that stay open.

### What the program does not do

* It does not pay a solver by itself. The root authority decides the tree; the program caps the total.
* It does not check that the problem exists or is published. The caller (the API) does that. `launch`
  is open to any wallet, so before it goes public, add an allow-list signer. Anyone who calls it also
  gets the prebuy.
* It trusts Meteora's program and Metaplex's. The layouts in `src/damm.rs` and `src/metadata.rs`
  were written by hand from MeteoraAg/damm-v2 and the Metaplex source. The tests catch a change.

### Build and test

```sh
cd contracts
cargo build-sbf                                   # target/deploy/problem_token.so
solana program dump -u mainnet-beta cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG /tmp/cp_amm.so
solana program dump -u mainnet-beta metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s /tmp/mpl.so
CP_AMM_SO=/tmp/cp_amm.so MPL_METADATA_SO=/tmp/mpl.so cargo test --features client
```

The `client` feature adds `damm::liquidity_for_supply` (sizes the pool so it takes the whole supply)
and `merkle::build`. The tests need the two dumps; without them they fail, unless
`POL_SKIP_CHAIN_TESTS=1`.

### CI

The `contracts` job in `.github/workflows/test.yml` checks formatting, builds for Solana and runs
these tests on every pull request and on `main`. It fetches Meteora's and Metaplex's programs from
mainnet and checks them against `external-programs.sha256`, so a run uses the exact
bytes the tests were written for. If Meteora upgrades its program the job fails on the hash: read
their change, re-run the tests locally against the new dump, then update the file
(`shasum -a 256 cp_amm.so mpl_token_metadata.so`).

### Verification

Four layers, from cheapest to strongest. Run all from `contracts/`.

| Layer | What it checks | Command | Time |
|---|---|---|---|
| Property tests | The fee maths, `Split::validate`, the claim arithmetic and the Merkle code, on random inputs: the three shares add up to `claimed`, a leaf is never a node, any single bit flipped in a leaf, proof or root fails, proofs over 20 hashes fail | `cargo test --features client --test props` | 1 s |
| Stateful fuzz | The real program in LiteSVM against the real DAMM v2 and Metaplex: random trades, `claim_fees`, `set_split`, `set_root` and `claim_solver` (honest, another solver's leaf, replays, a bad amount, a long proof, the wrong signer). After every step: lamports are conserved, `launch` never changes, the distribution account keeps its rent and holds exactly what came in less what went out, `claimed <= allocated <= received`, no solver gets more than their largest leaf, a failed step changes nothing, the temporary wrapped SOL account is closed, the locked liquidity is untouched. Each step must succeed exactly when a small model says it should | `cargo build-sbf && CP_AMM_SO=... MPL_METADATA_SO=... cargo test --features client --test fuzz` | 10 s |
| Kani proofs | The pure arithmetic in `src/math.rs`, for all inputs (see `FORMAL.md` for each harness) | `scripts/kani.sh` (needs `cargo install --locked kani-verifier --version 0.67.0 && cargo kani setup`) | 100 s |
| Integration tests | 20 hand-written cases, including the regressions below | `cargo test --features client --test launch` | 1 s |

The fuzz run is deterministic: a fixed seed, 40 launches of 40 steps. Run longer with
`POL_FUZZ_CASES=500 POL_FUZZ_STEPS=60 cargo test --release --features client --test fuzz -- --nocapture`
(a different `POL_FUZZ_SEED` gives a different run). A failure prints the seed, the case and every
step so far. `POL_PROP_CASES=100000` does the same for the property tests. CI runs everything above
in the `contracts` job.

**Assumptions and abstractions.** The proofs treat sha256 as an arbitrary function and `share` at
32 bits (the 64-bit result and the two-share sum are tested, not proven). `FORMAL.md` says exactly
where. The fuzz test finds bugs in the cases it reaches; it proves nothing.

**Not covered.** DAMM v2's and Metaplex's internals (the fuzz test uses their real binaries but does
not check them); the Solana runtime and the token program; sha256; economic attacks (a launcher
buying more in a later transaction, a root authority splitting the vault unfairly, trading
strategies); key management (who holds the admin and root keys); `launch` is open to anyone and a
stranger can take a problem's id first (the README says to add an allow-list before it is public);
`init_config` can be called by whoever gets there first after deploy, so deploy and set it up in
one go. The arithmetic proofs do not cover `move_lamports` or the instructions themselves.

**Found by this work.** (1) A fee wallet set to the `launch` account made `claim_fees` credit
`launch` without debiting it. The runtime's balance check stopped it (`UnbalancedInstruction`), but
the program now refuses by name (`SameAccount`): `a_fee_wallet_that_is_the_launch_account_is_refused_by_name`.
(2) `plan_claim` saturated `floor + owed`; it now refuses an overflow
(`a_vault_cannot_pay_past_its_rent_floor_at_the_top_of_u64`, a hardening, unreachable on chain).
Also checked and found sound, each with a test: no root before the first `claim_fees`, a
pre-made and pre-funded wrapped SOL account does not block `claim_fees`, the same account as
launchpad wallet, third wallet and caller, a prebuy of `u64::MAX`.

### Before a mainnet deploy

* The program id in `declare_id!` and `Anchor.toml` is a development key. Make a new keypair, keep
  it out of the repository (`*-keypair.json` is ignored), and replace the id.
* Decide who may call `launch`, and who holds the admin and root authority keys. The root authority
  can unfairly split the solver vault, so put it behind the payout review.
* Get the legal read first (see the Notion page "Problem tokens: a launchpad that funds bounties").
* Have the program audited. It holds fees, and it makes tokens that people will trade.
