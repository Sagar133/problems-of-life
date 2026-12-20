# What it can check

## What totum checks

totum is a language, written inside Python, for stating claims about nature and checking them. A
program is a `*.totum.py` file. totum checks:

- **Numbers with units**, exact, or with an error bound it can prove. It refuses floats: `0.015` must
  be written `exact("0.015")`, and a power that is not exact must go through `exp` and `log`.
- **Chemistry**: molecules from atoms and bonds, reactions that must balance in atoms and charge,
  acids and buffers, rates and catalysts, energies.
- **Physics** from particles to the universe, in a library of 309 programs at the pinned release
  (`src/lib` at `f9e66d0`), each law with the range it holds in. Outside its range a law refuses.
- **Biochemistry and genetics** in part: metabolites, pathways, energy budgets, sequences.
- **Proofs for every case**: a claim about all masses, speeds or amounts at once, written down as a
  certificate anyone can check again. Listed problems need these.

The full map is totum's own, `docs/specs/world.md` (read it with `totum_read`), with what is still
missing and what nobody knows.

## What it does not check

- A body. Whether a drug reaches a cell, how a person responds, what dose is right for someone.
- A diagnosis, a treatment, or a lab or trial result.
- That a reaction happens in a lab, or how fast it goes in a real vessel.
- Any number it was not given. A typical value (a half-life, an elimination rate) is checked only as
  written; whether it is right for a person is not.

## What "checked" means here

`check_claim` returns `passed` only when totum ran the program and every claim in it held. The
program is the claim: anyone can run it again with `uvx totum@0.10.0 <file>`. A pass says what it
rests on (its own numbers, a library law, assumptions). A refutation counts as much as a proof.

Papers, trials and pages found by `search_literature` are **sourced**: someone published them. They
are never called checked.
