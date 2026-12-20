# Formalize a proposed statement

The page of an approved proposed problem (`/problems/proposed/<c-id>`) accepts a `.totum.py` goal, a topic, and an explanation of the model and
scope. The page shows each contributor the status of their own drafts.

Use the library and proof rule that describe the original claim. The
[add a problem skill](../skills/maintainers/add-a-problem/SKILL.md) lists the starting points by domain.
For example, a gravitational motion draft can load the pinned `interacting_bodies` program,
build bodies with their masses and spatial coordinates, and use its gravity function to derive
the acceleration in the rates passed to `lasts`, `happens`, `joined`, or `reaches`. For a conserved
quantity, use `show(change(quantity, rates) == 0)`.

## Goal file

Begin with `from totum import *`. Use named assignments and one `@theorem` with no arguments.
Supply assumptions explicitly with `with given(...)`. Within the theorem you can name formulas
and rates before returning the goal directly.

Comment the file. A docstring at the top (the question, the model, the units, what the goal covers), a comment
on each quantity and each assumption, and a docstring on the theorem are expected, and
[comment a formalization](comment-a-formalization.md) says what to write. The published starter is your text:
comments, docstrings (one string in triple quotes) and line breaks are kept and published as written, and only the `@theorem` line and
`def name():` become `def name_goal():`. The checker refuses any other string on its own line, a hidden or control
character (zero-width, right-to-left, line separators; tabs are fine), and an encoding line such as
`# coding: utf-7`. Before it publishes, it checks that the published code is exactly the code it checked.

The checker refuses assumptions that no case meets. It looks for a case at random, as totum's `given`
does. When the only cases are hard to hit, name one, as in totum: `with given(x * y == 7, x - y == 6,
example=[x == 7, y == 1]):`. The example gives one exact number for each unknown in the assumptions,
with its unit when the unknown has one: `example=[x == quantity("7 m")]`. Use only names defined above
the theorem. The example goes into the starter unchanged and is not part of the rendered goal.

For a `show` goal the checker also looks, as briefly as totum does and then close to your example, for a case that
meets the assumptions and makes a claim false. If it finds one, it refuses the goal and names the case: no answer
could prove it.

A motion is checked the same way: some state has to meet what is given, what it starts from and its
`throughout`. When those conditions are hard to hit, give `lasts`, `happens` or `joined` its own example of a
starting state, as totum does: `happens(..., throughout=[...], example=[x == 0, y == 7])`.

There is no limit on the number of syntax nodes, so a large problem can be stated in full. What bounds a
goal is its size: the program is at most 16 KiB and its rendered goal at most 24 KiB, and each check runs
in its own container with 15 seconds and 768 MB.

A condition on a quantity that moves does not go in `given`. totum takes such a `given` only to define the
rates (a force that divides by a distance needs `distance > 0`), and does not assume it for the motion. The
checker refuses it, unless the goal also assumes the same condition, so that it is printed: in `start` or
`throughout`, or, for `lasts`, in `always` or `never_falls`, which are the start as well as the conclusion.
The same condition means the same formula and comparison (`b * a > 0` is `a * b > 0`). What is only
concluded does not count: `so`, the `always` of `joined` and the goal of `happens` are shown, not assumed.
To say where a motion starts, use `joined`, below. `reaches` always refuses such a `given`.

The automatic checker supports real `unknown(name, unit)` values, exact arithmetic, `abs`, `sqrt`,
`change`, and the goal forms below. It supports selected symbolic functions from 72 library programs:
motion and gravity (`interacting_bodies`, `mechanics`, `guided_motion`, `rubbing`, `orbits`, `tides`,
`spacetime`, `curved_spacetime`, `distances`, `expansion`, `blast_waves`, `least_action`,
`hamiltonian_motion`, `black_hole_paths`, `rotating_black_holes`, `galaxies`), fluids, gases and heat
(`fluids`, `gases`, `waves`, `surfaces`, `heat_flow`, `convection`, `diffusion`,
`statistical_mechanics`, `glasses`, `polymers`, `opposite_spins`, `starlight`), electricity and magnetism (`electrostatics`,
`magnetism`, `circuits`, `coils`, `charges_in_fields`, `conduction`, `electromagnetism`,
`magnetic_moments`, `noise`, `flicker_noise`, `lined_up_spins`, `remembering_magnets`,
`order_in_three_dimensions`, `alloys`), light and quantum (`light`, `matter_waves`, `optics`, `polarization`,
`photon_scattering`, `physical_qubits`, `cold_atoms`, `decoherence`, `open_systems`, `fine_structure`,
`shells`, `shell_model`), and chemistry and nuclei (`kinetics`, `thermodynamics`,
`heat_and_pressure`, `electrochemistry`, `solutions`, `catalysts`, `weak_attractions`,
`molecular_spectra`, `gamma_decay`, `barriers`, `titrations`, `carbon_acids`, `radical_chains`,
`metal_complexes`, `beta_spectrum`, `strong_force`, `electroweak`, `matter`). The exact functions are in `LIBRARY` in `verifier/formalize.py`.
Only functions that give an exact formula are there: the renderer has no exact form for exp, log or
sin, and a function with a decimal constant inside (Coulomb's constant, mu_0, the 2 pi of
`orbits.orbit_period`) cannot state a goal for every case. For a period, use `orbits.orbit_speed` and
write 2 pi as an exact bound that says which way it errs.
It reads the file as syntax, uses pinned Totum routines for the quantities, comparisons and rates,
and renders the unproved statement in an offline gVisor container. For astronomy it also checks
that varying a selected gravitational, orbital or spacetime formula changes the symbolic target.
The topic therefore decides which constructs a draft must use, rather than labelling it: the same
program that renders under `physics`, `chemistry` or `quantum` is refused under `astronomy` with "Use
Totum's gravity model in the rates, or an orbits or spacetime formula in the analytical goal." A
statement about a star that makes no orbital or relativistic claim belongs under `physics`.

Powers must be whole numbers from zero to eight: `u ** 3` renders, and `u ** exact("0.5")` is refused
with "Use whole powers from zero to eight." Use `sqrt` where a single square root is what you mean.

A scaling law written with roots is still statable, by raising the whole claim to the power that
clears them. A claim shaped `N == C * (U * a) ** (1/2) * nu ** (1/6) / D ** (2/3)` has no form the
checker takes as written. The roots are halves, sixths and thirds, so the sixth power clears them all:

    N ** 6 * D ** 4 == C ** 6 * (U * a) ** 3 * nu

Every exponent is now whole and within the limit. Two things decide whether this is still the claim
you meant. Raise **every** factor, the coefficient included: dropping `C ** 6` leaves a different
claim that renders just as well, and nothing will tell you. And an even power loses the sign, so
`N ** 6 == X ** 6` also holds where `N == -X`; it is the claim you meant only where the givens put
both sides at or above zero. Say so in `given` when it is not already there. An odd power keeps the
sign, so prefer one where the roots allow it.

| Goal | Accepted form |
| --- | --- |
| Algebra or conservation | `show(comparison)` |
| Invariant | `lasts(rates, always=[...], never_falls=[...], throughout=[...], so=[...])` |
| Eventual goal | `happens(goal, rates, counts_down=quantity, by=minimum_rate, throughout=[...])` |
| Arrival | `reaches(rates, start=[...], goal=[...], within=search_interval)` |
| Start and conclusion | `joined([], rates, start=[...], always=[...], throughout=[...], example=[...])` |
| One method for every start | `tells(rates, start=[...], endings=[ending("...", says(...)), ...], example=[...])` |
| A definite integral, inside any of these | `integral(F, [(x, 1)], by=x, start=a, end=b)` |

The open-goal format uses explicit `given` assumptions instead of the `above` shorthand. Totum's own
docstring shows `unknown("m", "kg", above=0)`, but `unknown` takes its name and unit only, so a keyword
there is refused with "Use positional arguments for formulas and library calls." Put the bound in
`given` instead: `with given(m > 0, ...)`.

### Where a motion starts: `joined`

`lasts` takes what it keeps as both the start and the conclusion, so "if `x` is 0 at first, then `v` stays
above 0" cannot be said with it. `joined` says it: `start` is assumed at the first moment, `always` is
what holds from then on, and `throughout` is assumed at every moment. The list in front is empty, because
the goal does not know which theorems the proof builds on. The solver puts their own there.

```python
from totum import *
x = unknown("x", "m")
v = unknown("v", "m/s")

@theorem
def keeps_going():
    return joined([], [(x, v), (v, 0)], start=[x == 0, v > 0], always=[v > 0])
```

The checker renders this goal (copied from a run):

```text
keeps_going
  v changes at the rate 0
  x changes at the rate v
  at first: x == 0 and v > 0
  so, from then on: v > 0
  # Totum open goal v1
```

A proof matches it when it has the same rates, the same `start`, `throughout` and `always`, and nothing
else: `joined([step], [(x, v), (v, 0)], start=[x == 0, v > 0], always=[v > 0])`, where `step` is a theorem
of the solver's own, such as `lasts([(x, v), (v, 0)], always=[v > 0])`. A proof with a weaker start, another
conclusion, or an extra `throughout` states something else and does not match.

What it needs and does not do:

- `start` and `always` are both needed. `throughout` and `example` are optional. `example` names a state
  that meets `given`, `start` and `throughout` (not `always`, which is the conclusion), as in `lasts`. It
  is kept in the starter and not printed in the goal. `once` and `using` are refused.
- The goal says that an unknown with no rate "never changes" when `given`, `start` or `always` mentions
  it, as `lasts` does. totum prints that line only when a theorem in the proof follows that unknown, so
  the solver's theorem has to mention it too. An unknown that only `throughout` mentions is not said to
  stay one number.
- No `once`. A claim such as "something happens in the end from this start" cannot be stated with it. A
  proof built on `happens`, `settles` or `once` prints a goal with a moment to wait for, and never
  matches a `joined` goal. `happens` states the claim only for every start, since it speaks of every motion
  that meets its `throughout`, and it cannot name a start.

### Whether one method tells the end: `tells`

Some questions ask for no single fact: "put in any exact start: is there one method that always stops and
says rightly how it ends?" `tells` states that. It needs a totum that has the word; with an older one the
checker says "The totum that the judges run has no tells yet."

```python
from totum import *
x = unknown("x")
w = unknown("w")
a = unknown("a")
N = unknown("N")
R = unknown("R")
gets_away = ending("it goes past every mark", says(once=[x > N], always=[x > N], for_each=[N]))
stays = ending("it stays behind a mark", says(always=[x <= R]), some=[R])

@theorem
def it():
    return tells([(x, w)], start=[x == a], endings=[gets_away, stays])
```

The checker renders this goal (copied from a run):

```text
it
  x changes at the rate w
  a, w are exact numbers, fractions such as 3/7, and never change
  at first: -a + x == 0
  there is one method of exact steps, the same for every such start, that always stops and gives one of these answers, which is then true of each motion from that start
  the answer 'it goes past every mark' says that all of this is so
  for each number N there is a moment, at the start or later, unless the motion ends first: -N + x > 0
  from that moment on, for that N: -N + x > 0
  the answer 'it stays behind a mark' says that there is a number R with which all of this is so
  from the start on: R - x >= 0
  # Totum open goal v1
```

- The goal has the answers and no method. The solver gives one in `method=`, and any method that totum can
  check matches. It is not in the pinned text.
- `start` gives each moving quantity one exact value, as in `x == a`. `given` may limit the exact numbers.
  A condition in `given` on what moves only lets a formula be written down, such as a pull that divides by a
  distance. It is not part of the goal, and the rendered text does not have it.
- Each ending has a name in plain words, of at most 80 characters, and one or more `says`. `for_each=[N]` is
  for any number, and `some=[R]` for a number that there is. Give `example` when the search finds no start.
- Check that every start has a right answer, or no method can exist. Where two answers meet, let them
  overlap: no method can tell "nearer than `d`" from "never nearer than `d`" when the motion only just gets
  there, but it can tell "nearer than 1.01 `d`" from "never nearer than `d`".
- "unless the motion ends first" makes an answer with `once` true of a motion that ends before that. Say in
  the docstring when a motion can end.
- "of each motion from that start" says nothing of a start at which the rates have no value, such as a
  distance of 0 that a pull divides by. Any answer is right there, so leave such starts out with what is
  given of the exact numbers, as in `a > 0` for a distance that starts at `a`.

### Definite integrals: `integral`

A formula of a goal may hold totum's definite integral, in a named formula above the theorem or in the
goal itself:

```python
u = unknown("u")
b = unknown("b")
# The area under the line u from 0 to b.
area = integral(u**2 / 2, [(u, 1)], by=u, start=0, end=b)


@theorem
def area_under_a_line():
    with given(b > 0):
        return show(area <= b**2)
```

Its pinned statement keeps the integral, not its value: `so: -integral(u du from 0 to b) + b**2 >= 0`.

- You exhibit the antiderivative `F` (here `u**2 / 2`). totum checks that it changes at the integrand and
  gives the integral the value `F(end) - F(start)`. It does not search for one.
- Write all three of `by`, `start` and `end` by name. The parameter changes at the rate 1.
- Start with a polynomial in the parameter and in names that stay fixed along the integral. For roots and
  division, totum needs the order of the ends and checks that the integrand and antiderivative have values
  throughout the interval. That takes an assumption on the parameter too: write `given(u > 0, b > 0)`, not only
  `given(b > 0)`, for `integral(b / u, [(u, 1)], by=u, start=1, end=2)`, and `given(u > 0, b > 1)` for
  `integral(sqrt(u), [(u, 1)], by=u, start=1, end=b)`. Without it totum refuses with "division by u, which could be
  zero" or "'u >= 0' does not hold in every case". A root of a number that is not exact, such as `sqrt(2)`, is
  refused, since nothing can be proved for every case with it. See totum's `docs/specs/integrals.md`.
  The goal checker refuses logarithms, `exp`, wave integrals (`sin`, `cos`) and integrals by parts.
- An integral may move with a motion, as `b` does in `lasts([(b, 1)], ..., so=[area > 0])`.

A claim with several parts states them together, joined with `and`, up to 8:
`return show(part_a) and show(part_b)`. The parts may be of different kinds (`show(...) and reaches(...)`)
and share the theorem's `given`. Each part is rendered as one block, and the blocks are sorted, so the
pinned statement does not depend on the order in which they are written. A proof shows every part and
nothing else in that theorem, in any order: a proof of some of the parts, or with an extra `show`,
proves a different statement. Put helper facts in other theorems or in `show(..., using=[...])`. With one
part the statement is exactly what it was before. More elaborate Totum models go through the same
pipeline: propose the full program with `pol propose`. When you use `reaches`, distinguish the search
interval from a mathematical deadline in the statement.

## Substance

A draft that renders here can still be refused on submission with 400
`statement_not_substantive`. The rule is applied by the backend
(`internal/catalog/substance.go`), not by `check()`, so it is written out here: a program that passes
every check in this repo can still fail it, and the message is otherwise the only statement of it.

A problem on this site says something about the world. A program whose theorem is only arithmetic on
plain unitless numbers says nothing a Lean file would not say. The rules are static and cheap: they
read the program as text and never run it. A program is substantive when it has **at least one** of
these signals, outside comments and docstrings.

| Signal | What counts |
| --- | --- |
| Library | `use("kinetics")`, and then called. Bound to a name and never used again does not count. |
| Unit | `unknown("m", "kg")` with a unit that is not empty and not `"1"`. |
| Quantity | `quantity("7 m")` or `measured("7 m", source)`. |
| Vocabulary | `molecule`, `ion`, `reaction`, `balance`, `read_smiles`, `dna`, `rna`, `protein`. |
| Dynamics | rates, `event`, `lasts`, `hits`, `settles` and the like: how something moves in time. |

So the cheapest way to pass is usually to give the unknowns their real units, which a statement about
a measured quantity has anyway. A unit also lets `given` state a sourced range in those units, and the
goal stays unit-free either way.

Writing the story only in comments does not count, because comments are not read. There is no topic
where bare arithmetic is allowed by default: the catalog's topic list has no mathematics.

## Review and publish

The internal worker checks drafts in queue order with the deployed pin. The admin API
lists checked drafts with their Totum constructs, source text, submitted program and pinned goal.
Use the note to explain which library models the claim, how the rates and conditions represent that
model, and whether the conclusion answers the intended question. A certificate checker cannot
decide whether an assumption or simplification changes the question.

An approval prepares the catalog entry. An admin publishes it with
`POST /api/admin/formalizations/{id}/publish` while the source and Totum pin are current.
The usual catalog writer stores the statement in MongoDB and the program in S3.
The proposed problem's page links to the proof page, and the same ID carries the votes
and bounty through to the formal problem.

For new drafts, publication credits the formalizer with 20 points after the site matches the
catalog entry to the approved draft, its source statement, and its pinned goal. The author of
the proposed statement can earn 1 point at statement approval. Formalizer badge tiers are
1, 5, and 20 credited publications.
