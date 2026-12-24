"""Read a declarative Totum goal and render its statement without attempting its proof."""

import annotationlib
import ast
import contextlib
import functools
import inspect
import io
import json
import operator
import random
import re
import sys
import tokenize
import unicodedata
from fractions import Fraction
from pathlib import Path

from totum import certificates, checker, cos, exact, exp, library, log, pi, prover, prover_core, quantity, sin, sqrt, witness
from totum.orbits import _check_goal, _has_a_state, _how_long
from totum.errors import ChemError
from totum.evidence import gather, shown_here

from goal_statement import canonical_goal

NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")
# A theorem name may be longer than a variable's: some come from a repository whose names they have to match (#88).
THEOREM_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,79}")
DISPLAY_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?: [A-Za-z0-9_]+)*")
ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
COMPARISONS = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
               ast.Eq: operator.eq, ast.NotEq: operator.ne}
# The library functions an open goal may call. Each one, given unknowns, returns an exact formula, so the
# statement can be rendered without running anything; a function that simulates, samples or needs a decimal
# constant inside (orbits.orbit_period multiplies by a decimal 2 pi) cannot state a goal for every case, and
# exp, log, sin and cos are rendered as named unknowns: the goal states the form without proving any
# analytic identity (sin^2 + cos^2 = 1, e^{a+b} = e^a e^b, etc.), which is safe — a solver who
# proves the goal must discover those identities from the library's laws. Laws written with these
# functions (first-order decay, Beer's law, Snell's law) are left out because the library has no
# exact decimal for the constants inside them.
# test_formalize.test_every_enabled_function_renders_a_goal calls each one through check().
LIBRARY = {
    # Motion and gravity
    "interacting_bodies": {"body", "gravity", "spring", "energy_of_motion"},
    "mechanics": {"fall_time", "kinetic_energy", "momentum", "work", "rest_energy"},
    "guided_motion": {"atwood_acceleration", "atwood_with_pulley"},
    "rubbing": {"critical_damping", "damping_rate", "driven_amplitude", "natural_frequency", "quality_factor", "stopping_distance", "power_taken"},
    "orbits": {"orbit_period", "orbit_speed", "escape_speed", "two_body_period"},
    "tides": {"sea_rise"},
    "spacetime": {"interval"},
    "curved_spacetime": {"bend_of_light", "schwarzschild_radius"},
    "distances": {"distance_from_parallax", "without_dust"},
    "expansion": {"redshift"},
    "blast_waves": {"front_pressure", "front_speed"},
    "least_action": {"falling", "spring", "planet"},
    "hamiltonian_motion": {"spring", "planet"},
    "black_hole_paths": {"stretch_at_edge"},
    "rotating_black_holes": {"orbit_pace"},
    "galaxies": {"visible_speed"},
    # Fluids, gases, heat
    "fluids": {"pressure_below", "floating_share", "flow_energy", "reynolds", "pressed_force"},
    "gases": {"ideal_gas_volume"},
    "waves": {"liquid_sound_speed"},
    "surfaces": {"curvature", "surface_energy"},
    "heat_flow": {"diffusivity", "rayleigh", "resistance"},
    "convection": {"cooling_time_constant", "prandtl_number", "reynolds_number", "transfer_coefficient", "rigid_rayleigh_bound", "zuber_flux_to_the_fourth"},
    "diffusion": {"forgetting_time", "mean_square", "spread_rate"},
    "statistical_mechanics": {"mean_square_speed", "peak_wavelength"},
    "glasses": {"maxwell_strain", "maxwell_time", "column_squash"},
    "polymers": {"shear_modulus", "youngs_modulus", "pulled_energy", "strand_density"},
    "opposite_spins": {"molar_volume"},
    "starlight": {"electrons_at"},
    # Electricity and magnetism
    "electrostatics": {"force", "potential_energy", "force_exact", "potential_energy_exact"},
    "magnetism": {"field_of_wire", "field_in_coil", "force_on_charge", "circle_radius"},
    "circuits": {"heat_per_time", "power", "stored_energy", "in_series", "in_parallel"},
    "coils": {"energy_in_coil"},
    "charges_in_fields": {"filter_speed"},
    "conduction": {"conductivity", "drift_speed", "hall_coefficient", "hall_resistance", "hall_voltage"},
    "electromagnetism": {"light_pressure"},
    "magnetic_moments": {"level_energy", "push", "resonance", "turning_round"},
    # signal_to_noise takes the square root of a formula that Totum 0.10 cannot render exactly.
    "noise": {"thermal_noise", "band_of_average"},
    "flicker_noise": {"relative_noise", "meeting_frequency"},
    "lined_up_spins": {"strength"},
    "remembering_magnets": {"wall_energy"},
    "order_in_three_dimensions": {"temperature_in_couplings"},
    "alloys": {"critical_temperature"},
    # Light and quantum
    "light": {"matter_wavelength", "photon_energy", "photon_momentum", "threshold"},
    "matter_waves": {"wavelength"},
    "optics": {"reflected_share", "sharpest_angle"},
    "polarization": {"glare_angle_tangent"},
    "photon_scattering": {"depth", "boosted"},
    "physical_qubits": {"turning_rate", "pulse_time"},
    "cold_atoms": {"circulation_quantum", "recoil_limit"},
    "decoherence": {"visibility"},
    "open_systems": {"phase_time"},
    "fine_structure": {"lande_factor"},
    "shells": {"capacity"},
    "shell_model": {"spin_orbit"},
    # Chemistry and nuclei
    "kinetics": {"half_life_second_order", "left_second_order", "rate"},
    "thermodynamics": {"gibbs_change"},
    "heat_and_pressure": {"helmholtz_change"},
    "electrochemistry": {"cell_gibbs_change"},
    "solutions": {"absorbance"},
    "barriers": {"isotope_ceiling", "kinetic_isotope_ceiling", "barrier_energy", "joined_mass", "zero_point_energy"},
    "catalysts": {"michaelis_constant", "saturation", "top_speed"},
    "weak_attractions": {"lennard_jones_energy", "london_c6"},
    "molecular_spectra": {"reduced_mass", "well_depth", "morse_dissociation", "shift_in_ppm"},
    "gamma_decay": {"recoil"},
    "titrations": {"equivalence_volume"},
    "carbon_acids": {"hammett_miss"},
    "radical_chains": {"step_heat"},
    "metal_complexes": {"spin_only_moment"},
    "beta_spectrum": {"shape"},
    "strong_force": {"color_pull"},
    "electroweak": {"height"},
    "matter": {"particles"},
}


# Goals that one open program may state, joined with `and`.
MAX_GOALS = 8
# What bounds an open goal (team#91): not a count of syntax nodes, so a large problem can be stated in
# full, but the size of the program, which the API, `pol` and the site form already cap at 16 KiB, and
# the size of the rendered goal, which the API stores up to 24 KiB (pol-golang-backend
# internal/proposals/formalizations.go: raise both together). Each check also runs in its own
# container with 15 s and 768 MB (pol-golang-backend internal/worker/kube_formalize.go).
MAX_PROGRAM_BYTES = 16 << 10
MAX_STATEMENT_BYTES = 24 << 10
# The longest starter the site stores (checkedResultOK in pol-golang-backend internal/proposals/formalizations.go).
MAX_STARTER_BYTES = 2 * MAX_PROGRAM_BYTES
# What people cannot see in a file: control characters other than newline and tab, format characters (zero width,
# right-to-left overrides), line and paragraph separators, and lone surrogates.
HIDDEN = {"Cc", "Cf", "Zl", "Zp", "Cs"}
# PEP 263: a comment line of this shape in the first two lines sets how Python decodes the file.
TRIPLE_QUOTES = ('"""', "'''")
ENCODING = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")


# What to do instead, for the arguments of totum's joined that an open goal does not take.
NOT_IN_JOINED = {
    "once": "A claim about one later moment is not supported: say what holds from then on in always.",
    "using": "The solver gives their own helper claims in the proof.",
}


# Whether the totum installed here can say that one method tells how a motion ends. A goal that its solver could
# not prove, because the judges' totum is older, is refused.
TELLS = "tells" in certificates._FIELDS
# The name of an answer in a tells goal, as totum's ending takes it: plain words, as it is printed.
ENDING_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]*(?: [A-Za-z0-9]+)*")


class Invalid(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def require_fits(name, law, count):
    """Refuse a call with too few or too many arguments, and say which ones the law takes."""
    parts = inspect.signature(law, annotation_format=annotationlib.Format.STRING).parameters.values()
    if any(one.kind == one.VAR_POSITIONAL for one in parts):
        return
    places = [one for one in parts if one.kind in (one.POSITIONAL_ONLY, one.POSITIONAL_OR_KEYWORD)]
    needed = [one for one in places if one.default is one.empty]
    said = ", ".join(one.name.rstrip("_") + ("" if one in needed else " (may be left out)") for one in places)
    require(len(needed) <= count <= len(places), f"{name} takes {said or 'no arguments'}, in that order. It was given {count}.")


class Goal:
    def __init__(self, definitions, perturb=None):
        self.definitions = definitions
        self.values = {}
        self.constructs = set()
        self.names = set()
        self.forces = {}
        self.perturb = perturb
        # The library calls that show something of their own, such as that a speed is slow enough for Newton.
        self.says_more = set()
        # True while given is read, in its assumptions or its example: only there may a number
        # carry its unit, as in quantity("7 m"). The goal itself stays unit-free, so what gets
        # pinned reads the same whatever units the ranges were measured in.
        self.measured = False

    def get(self, name):
        require(name in self.definitions, "Define each name before it is used.")
        if name not in self.values:
            self.values[name] = self.read(self.definitions[name])
        return self.values[name]

    def read(self, node):
        if isinstance(node, ast.Name):
            return pi if node.id == "pi" else self.get(node.id)
        if isinstance(node, ast.Constant) and type(node.value) is int:
            require(abs(node.value) <= 10**12, "Use exact numbers of at most 12 digits.")
            return Fraction(node.value)
        if isinstance(node, (ast.List, ast.Tuple)):
            return tuple(self.read(one) for one in node.elts)
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
            value, index = self.read(node.value), node.slice.value
            require(isinstance(value, (list, tuple)) and type(index) is int and 0 <= index < len(value),
                    "Select a vector component with its nonnegative integer index.")
            return value[index]
        if isinstance(node, ast.Attribute) and node.attr in ("mass", "place", "velocity"):
            body = self.read(node.value)
            require(hasattr(body, "place") and hasattr(body, "velocity"), "Use place, velocity or mass of a body.")
            return getattr(body, node.attr)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -self.read(node.operand)
        if isinstance(node, ast.BinOp):
            left, right = self.read(node.left), self.read(node.right)
            if isinstance(node.op, ast.Pow):
                require(isinstance(right, Fraction) and right.denominator == 1 and -8 <= right <= 8 and right != 0,
                        "Use whole powers from -8 to 8, excluding zero.")
                return left ** int(right)
            if type(node.op) in ARITHMETIC:
                return ARITHMETIC[type(node.op)](left, right)
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARISONS:
            return COMPARISONS[type(node.ops[0])](self.read(node.left), self.read(node.comparators[0]))
        if isinstance(node, ast.Call):
            return self.call(node)
        raise Invalid("Use named formulas, exact arithmetic, comparisons and supported Totum calls.")

    def call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id == "integral":
            return self.integral(node)
        require(not node.keywords, "Use positional arguments for formulas and library calls.")
        if isinstance(node.func, ast.Name):
            name = node.func.id
            if name == "unknown":
                require(1 <= len(node.args) <= 2, 'Write unknown("name", "unit"). Put bounds in given.')
                words = [string(arg) for arg in node.args]
                require(len(words[0]) <= 40 and DISPLAY_NAME.fullmatch(words[0]) and words[0] not in self.names,
                        "Give each unknown its own plain name.")
                self.names.add(words[0])
                self.constructs.add(name)
                return prover.unknown(*words)
            if name == "exact":
                require(len(node.args) == 1, "Give exact one decimal string.")
                number = string(node.args[0])
                require(re.fullmatch(r"-?[0-9]{1,12}(?:\.[0-9]{1,12})?", number), "Use a short exact decimal.")
                return exact(number)
            if name == "use":
                require(len(node.args) == 1 and string(node.args[0]) in LIBRARY,
                        "Choose an enabled Totum library program.")
                program = string(node.args[0])
                self.constructs.add(program)
                return library.use(program)
            if name == "quantity":
                require(self.measured and len(node.args) == 1,
                        'Use quantity("7 m") in given, for an unknown with a unit, and not in the goal.')
                return quantity(string(node.args[0]))
            functions = {"abs": abs, "cos": cos, "exp": exp, "log": log, "sin": sin, "sqrt": sqrt, "change": prover.change}
            if name in functions:
                self.constructs.add(name)
                return functions[name](*(self.read(arg) for arg in node.args))
            value = self.get(name)
            force = self.forces.get(id(value))
            require(force is not None, "Only a force from a supported Totum model can be called by its variable.")
            result = value(*(self.read(arg) for arg in node.args))
            return tuple(2 * component for component in result) if self.perturb == force else result

        require(isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name),
                "Call a supported function on a named Totum library program.")
        module = self.definitions.get(node.func.value.id)
        require(isinstance(module, ast.Call) and isinstance(module.func, ast.Name) and module.func.id == "use",
                "Load the Totum program with use before calling its functions.")
        program = string(module.args[0]) if len(module.args) == 1 else ""
        name = node.func.attr
        require(name in LIBRARY.get(program, ()), "That library function is unavailable for open goals.")
        law, values = getattr(self.get(node.func.value.id), name), [self.read(arg) for arg in node.args]
        construct = f"{program}.{name}"
        require_fits(construct, law, len(values))
        if construct == "fine_structure.lande_factor":
            require(all(isinstance(value, (int, Fraction)) for value in values),
                    "Give fine_structure.lande_factor exact angular momentum numbers.")
        with gather(construct):
            result = law(*values)
            if shown_here():
                self.says_more.add(construct)
        self.constructs.add(construct)
        if program == "interacting_bodies" and name in ("gravity", "spring"):
            self.forces[id(result)] = construct
        elif self.perturb == construct:
            return 2 * result
        return result

    def integral(self, node):
        """totum's definite integral, `integral(F, [(x, 1)], by=x, start=a, end=b)`: F(b) - F(a) by the
        fundamental theorem, from the antiderivative F that the writer exhibits. totum checks that F has
        the rate it says, and refuses what its integral does not take (docs/specs/integrals.md there)."""
        words = [kw.arg for kw in node.keywords]
        require(len(node.args) == 2 and sorted(words) == ["by", "end", "start"],
                "Write integral(F, [(x, 1)], by=x, start=a, end=b): the antiderivative, the rate of x, and the ends.")
        self.constructs.add("integral")
        ends = {kw.arg: self.read(kw.value) for kw in node.keywords}
        return prover.integral(self.read(node.args[0]), self.read(node.args[1]), **ends)

    def claims(self, nodes):
        values = [self.read(node) for node in nodes]
        require(all(isinstance(value, prover.Claim) for value in values),
                "Write comparisons of unknowns. A constant or Boolean cannot state the goal.")
        return values

    def named(self, node, word):
        """A call such as ending(...), written in place or under a name of its own."""
        if isinstance(node, ast.Name) and node.id in self.definitions:
            node = self.definitions[node.id]
        require(isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == word,
                f"Write {word}(...) there, or the name of one.")
        require(all(kw.arg for kw in node.keywords) and len({kw.arg for kw in node.keywords}) == len(node.keywords),
                f"Give each argument of {word} once, by name.")
        return node, {kw.arg: kw.value for kw in node.keywords}

    def free(self, node, word):
        """The unknowns that an answer speaks of: any number, or some number."""
        if node is None:
            return []
        require(isinstance(node, (ast.List, ast.Tuple)) and node.elts, f"Give {word} as a list of unknowns, as in {word}=[N].")
        found = [prover._alone(self.read(one)) for one in node.elts]
        require(all(one is not None and prover._is_ordinary_name(one) for one in found),
                f"Give {word} as a list of unknowns, as in {word}=[N].")
        return found

    def ending(self, node):
        """One answer that a method may give: its name, and what it then says of the motion."""
        call, args = self.named(node, "ending")
        require(args.keys() <= {"some"}, "Write ending(\"its name\", says(...), some=[R]).")
        require(len(call.args) >= 2, "Give each ending a name and what it says: ending(\"it stays\", says(always=[x > 0])).")
        name = string(call.args[0])
        require(len(name) <= 80 and ENDING_NAME.fullmatch(name), "Name each ending in plain words, such as \"it comes back\".")
        return {"name": name, "some": self.free(args.get("some"), "some"), "says": [self.says(one) for one in call.args[1:]]}

    def says(self, node):
        """One thing that an answer says of the motion from its start on."""
        said, words = self.named(node, "says")
        require(not said.args and words.keys() <= {"once", "always", "for_each"},
                "Write says(once=[...], always=[...], for_each=[N]), by name.")

        def claims(word):
            node = words.get(word, ast.List(elts=[]))
            require(isinstance(node, (ast.List, ast.Tuple)), f"Give {word} as a list of comparisons.")
            return self.claims(node.elts)

        once, always = claims("once"), claims("always")
        require(once or always, "Say what each answer means, in once or always.")
        return {"each": self.free(words.get("for_each"), "for_each"), "goal": once, "always": always}

    def tells(self, call, given):
        """Whether one method tells how a motion ends. The goal has the answers, and not the method."""
        require(TELLS, "The totum that the judges run has no tells yet.")
        require(len(call.args) == 1, "Write tells(rates, start=[...], endings=[...]).")
        args = {kw.arg: kw.value for kw in call.keywords}
        require(len(args) == len(call.keywords) and None not in args, "Give each argument of tells once, by name.")
        require(args.keys() <= {"start", "endings", "example"},
                "Use only start, endings and example in tells. The solver gives the method.")
        rates = prover._rates(self.read(call.args[0]))
        require(rates and any(rate.top for rate in rates.values()), "Define a motion with a nonzero rate.")
        for word in ("start", "endings"):
            require(isinstance(args.get(word), (ast.List, ast.Tuple)) and args[word].elts, f"Give {word} in tells, as a list.")
        start = self.claims(args["start"].elts)
        endings = [self.ending(one) for one in args["endings"].elts]
        free = {one.number for ending in endings for one in ending["some"]}
        free |= {one.number for ending in endings for part in ending["says"] for one in part["each"]}
        # A condition in given on what moves, or on a number of an answer, only lets a formula be written, such as
        # a pull that divides by a distance. The start says where everything begins, so nothing is left out.
        about = [c for c in given if not prover._mentions(c.of, rates.keys() | free)]
        spoken = [*rates.values(), *(c.of for c in [*start, *about])]
        spoken += [c.of for ending in endings for part in ending["says"] for c in [*part["goal"], *part["always"]]]
        exact = {n.number for n in prover._unknowns_in(spoken)} - rates.keys() - free
        table = witness._Table()
        shown = prover.Shown("tells", tuple(about), rates=rates, fixed=frozenset(exact))
        _, data = witness._motion(table, shown)
        return table, {**data, "rule": "tells", "given": about, "start": start, "always": [], "throughout": [],
                       "goal": [], "endings": endings}

    def motion(self, call, given):
        if call.func.id == "tells":
            return self.tells(call, given)
        kind = call.func.id
        count = 2 if kind in ("happens", "joined") else 1
        require(len(call.args) == count,
                "Write joined([], rates, start=[...], always=[...]): an empty list, then the rates."
                if kind == "joined" else f"Include the rates in {kind}.")
        rates = prover._rates(self.read(call.args[-1]))
        require(rates and any(rate.top for rate in rates.values()), "Define a motion with a nonzero rate.")
        allowed = {
            # example names a starting state, as it does in totum's lasts and happens (#80).
            "lasts": {"always","never_falls","throughout","so","example"},
            "happens": {"counts_down","by","throughout","example"},
            "reaches": {"start","goal","within"},
            # joined puts theorems together. Here the solver's theorems are not known, so the list is empty,
            # and what is assumed at the start is told in start, which lasts cannot do.
            "joined": {"start","always","throughout","example"},
        }[kind]
        args = {kw.arg:kw.value for kw in call.keywords}
        if kind == "joined":
            require(len(args) == len(call.keywords) and None not in args, "Give each argument of joined once, by name.")
            for word in sorted(args.keys() - allowed):
                raise Invalid(f"Remove {word}. " + NOT_IN_JOINED.get(word, "")
                              + " Use only start, always, throughout and example in joined.")
            theorems = call.args[0]
            require(isinstance(theorems, (ast.List, ast.Tuple)) and not theorems.elts,
                    "Give joined an empty list of theorems, as in joined([], rates, start=[...], always=[...]). "
                    "The solver puts their own theorems in that list.")
        require(len(args) == len(call.keywords) and args.keys() <= allowed, f"Use the supported {kind} arguments.")

        def claims(word):
            node = args.get(word, ast.List(elts=[]))
            require(isinstance(node, (ast.List, ast.Tuple)), f"Give {word} as a list of comparisons.")
            return self.claims(node.elts)

        assumptions = [c for c in given if not prover._mentions(c.of, rates)]
        throughout = claims("throughout")
        start, conclusion, goal, counted = [], [], [], []
        if kind == "lasts":
            # totum's lasts takes always with no default, so a goal without it cannot run (#80).
            require("always" in args, "Give always in lasts, as always=[] when every condition is in never_falls.")
            strict, weak = claims("always"), claims("never_falls")
            require(all(c.kind == ">" for c in strict) and all(c.kind == ">=" for c in weak),
                    "Use strict comparisons in always and weak comparisons in never_falls.")
            start = strict + weak
            require(start, "Say what lasts in always or never_falls.")
            conclusion = start + claims("so")
            followed = [c.of for c in start]
        elif kind == "joined":
            start, conclusion = claims("start"), claims("always")
            require(start and conclusion,
                    "Give joined both start=[...], where the motion starts, and always=[...], what holds from then on.")
            followed = [c.of for c in start + conclusion]
        elif kind == "happens":
            require({"counts_down","by"} <= args.keys(), "Give a decreasing quantity and its minimum decrease rate.")
            followed = [prover._formula(self.read(args[key])) for key in ("counts_down","by")]
            require(all(value is not None for value in followed), "Give formulas for counts_down and by.")
            goal = self.claims(call.args[:1])
            # What totum's happens shows for every state where the goal is not met: counts_down is at least
            # zero, and falls at a rate of at least by. The example is such a state, so both must hold there (#97).
            counting, rate = followed
            try:
                counted = [counting >= 0, -counting.change(rates) - rate >= 0]
            except ChemError:
                counted = []  # totum says why when it runs the goal; this check only adds a refusal it can be sure of
        else:
            start, goal = claims("start"), claims("goal")
            require(start and goal and "within" in args, "Give the starting box, arrival goal and search interval.")
            _how_long(self.read(args["within"]), rates)
            _check_goal(goal)
            require(len(assumptions) == len(given), "Put conditions on moving quantities in the starting box.")
            require(_has_a_state([*assumptions,*start],rates), "Give a consistent starting box for the motion.")
            followed = [*rates.values(), *(c.of for c in start + goal)]

        if kind != "reaches":
            # totum does not assume a condition on a moving quantity in given: it only helps to define the rates
            # (a force that divides by a distance needs distance > 0). A goal that dropped it without a word
            # would let its writer think it was assumed. So it is kept only when the printed goal assumes the
            # same condition: in start or throughout. For lasts, what is in always and never_falls is the start as
            # well as the conclusion, so it counts. What is only concluded (so, always of joined, the goal of
            # happens) is shown, not assumed, so it does not.
            said = {identity(c) for c in start + throughout}
            moving = [c for c in given if prover._mentions(c.of, rates) and identity(c) not in said]
            if moving:
                raise Invalid(f"given has the condition {moving[0]}, which is about a moving quantity, and the goal "
                              "would leave it out. A starting state goes in start of joined([], rates, start=[...], "
                              "always=[...]), and what holds at every moment in throughout. A condition that start or "
                              "throughout also says is kept; in lasts, always and never_falls are the start.")
        require(any(prover._mentions(c.of,rates) for c in conclusion + goal),
                "The conclusion must constrain at least one moving quantity.")
        still = {n.number for n in prover._unknowns_in(followed + [c.of for c in assumptions]) if n.number not in rates}
        table = witness._Table()
        shown = prover.Shown(kind,tuple(assumptions),rates=rates,fixed=frozenset(still))
        _, data = witness._motion(table,shown)
        # Only joined says "at that moment too" or "from that moment on": with no goal there is nothing to wait for.
        return table, {**data,"rule":kind,"given":assumptions,"start":start,"always":conclusion,
                       "throughout":throughout,"goal":goal,**({"at_once":True} if kind == "joined" else {}),
                       **({"counted":counted} if counted else {})}


def identity(claim):
    """What makes two claims the same condition: the comparison and the formula itself, not its printed text.

    The text is not enough: the product of a and b prints as "a b", which an unknown may be named. The formula
    is its terms, what it is divided by, its unit, and the roots and logs that it needs a value of.
    """
    of = claim.of
    return claim.kind, of.dimension, frozenset(of.top.items()), frozenset(of.below.items()), of.needs


def string(node):
    require(isinstance(node, ast.Constant) and isinstance(node.value, str) and 0 < len(node.value) <= 100,
            "Use a short quoted string.")
    require(node.value.isascii() and node.value.isprintable(), "Use printable ASCII inside Totum strings.")
    return node.value


def is_docstring(node):
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def read(program):
    """The program's text as the checker reads it: one kind of line end, nothing hidden, no encoding line."""
    require(len(program.encode("utf-8", "surrogatepass")) <= MAX_PROGRAM_BYTES,
            f"The program is too long: keep it to {MAX_PROGRAM_BYTES // 1024} KiB.")
    text = program.replace("\r\n", "\n")
    for number, line in enumerate(text.split("\n"), 1):
        for character in line:
            require(character == "\t" or unicodedata.category(character) not in HIDDEN,
                    f"Line {number} has a hidden or control character (U+{ord(character):04X}). Remove it: only "
                    "letters, signs, spaces and tabs may be in the file, because people read it and solvers run it.")
    require_no_encoding(text)
    return text


def require_no_encoding(text):
    """Python reads a coding line (PEP 263) in the first two lines before anything else: with # coding: utf-7 a
    comment can decode to code when the file is read from disk, though it looked like a comment here."""
    for line in text.split("\n")[:2]:
        require(not ENCODING.match(line),
                f"Remove the encoding line {line.strip()!r}: it changes how Python reads the file, so a comment could "
                "become code. The file is UTF-8 without it.")


def docstrings(tree):
    """Where a docstring may be: at the top of the file (or right after the import) and at the start of a function.
    Gives each one there is, as the node that holds it and its place in that node's body."""
    after_import = len(tree.body) > 1 and isinstance(tree.body[0], ast.ImportFrom)
    places = [(tree, 0), (tree, 1)] if after_import else [(tree, 0)]
    for owner, place in places + [(n, 0) for n in tree.body if isinstance(n, ast.FunctionDef)]:
        if len(owner.body) > place and is_docstring(owner.body[place]):
            yield owner, place


def require_readable_strings(program):
    """The site's gates read a program with its comments and triple-quoted strings blanked (stripNonCode in
    pol-golang-backend internal/catalog/substance.go), taking a triple-quoted string to end at the first three
    quotes, escaped or not. So nothing written in a string may read as code there: a docstring is one string in
    triple quotes, and no triple-quoted string holds its own closing quotes. Comments are safe as long as that
    holds."""
    source = Source(program)
    for token in source.tokens:
        require(not tokenize.tok_name[token.type].endswith("STRING_START"),
                f"Line {token.start[0]}: write strings without an f-string or t-string.")
        if token.type == tokenize.STRING:
            body = token.string.lstrip("rRbBuUfF")
            require(body[:3] not in TRIPLE_QUOTES or body.find(body[:3], 3) == len(body) - 3,
                    f"Line {token.start[0]}: a string holds its own closing quotes (such as \\\"\"\"). Take them out, or "
                    "put a space before the quotes that end the string.")
    for owner, place in docstrings(ast.parse(program)):
        node = owner.body[place]
        strings = [t.string for t in source.tokens
                   if t.type == tokenize.STRING and source.at(node) <= source.where(t) < source.at(node, end=True)]
        require(len(strings) == 1 and strings[0].lstrip("rRuU")[:3] in TRIPLE_QUOTES,
                f"Line {node.lineno}: write a docstring as one string in triple quotes, \"\"\"like this\"\"\".")


def parse(program):
    program = read(program)
    root = ast.parse(program)
    nodes = root.body[:]
    # An optional docstring, before the import or right after it, and one in the theorem: the author's text.
    if nodes and is_docstring(nodes[0]):
        nodes.pop(0)
        require(nodes and isinstance(nodes[0], ast.ImportFrom), "Write from totum import * right after the docstring.")
        documented = True
    else:
        documented = False
    if nodes and isinstance(nodes[0], ast.ImportFrom):
        header = nodes.pop(0)
        require(header.module == "totum" and header.level == 0 and len(header.names) == 1
                and header.names[0].name == "*", "Use from totum import *.")
        if not documented and nodes and is_docstring(nodes[0]):
            nodes.pop(0)
    require(nodes and isinstance(nodes[-1], ast.FunctionDef), "Finish with one @theorem.")
    theorem = nodes.pop()
    params = theorem.args
    decorator = theorem.decorator_list[0] if len(theorem.decorator_list) == 1 else None
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    require(THEOREM_NAME.fullmatch(theorem.name) and theorem.name != "stated" and not (params.posonlyargs or params.args or params.kwonlyargs
            or params.vararg or params.kwarg or theorem.returns or theorem.type_params)
            and isinstance(target, ast.Name) and target.id == "theorem",
            "Declare one plain @theorem function with no parameters.")
    # As in totum 0.10, @theorem(example=[x == 2, ...]) gives one exact instance, which totum checks against the
    # assumptions and the goal even while the goal is unproved.
    instance = []
    if isinstance(decorator, ast.Call):
        require(not decorator.args and len(decorator.keywords) == 1 and decorator.keywords[0].arg == "example",
                "Give @theorem only example=[...], as @theorem(example=[x == 2, y == 1]).")
        listed = decorator.keywords[0].value
        require(isinstance(listed, (ast.List, ast.Tuple)) and listed.elts,
                "Give the theorem example as a list such as @theorem(example=[x == 2, y == 1]).")
        instance = listed.elts
    definitions = {}
    body = theorem.body[:]
    if body and is_docstring(body[0]):
        body.pop(0)
    assumptions, example = [], []
    if len(body) == 1 and isinstance(body[0], ast.With):
        block = body[0]
        require(len(block.items) == 1, "Use one with given block.")
        item = block.items[0]
        context = item.context_expr
        require(item.optional_vars is None and isinstance(context, ast.Call) and isinstance(context.func, ast.Name)
                and context.func.id == "given" and context.args,
                "Put explicit assumptions in with given(...).")
        # As in totum's given, example=[x == 2, ...] names a case that meets the assumptions (#80).
        require(all(kw.arg == "example" for kw in context.keywords) and len(context.keywords) <= 1,
                "Give given only assumptions and example=[...].")
        if context.keywords:
            listed = context.keywords[0].value
            require(isinstance(listed, (ast.List, ast.Tuple)) and listed.elts,
                    "Give example as a list such as example=[x == 2, y == 1].")
            example = listed.elts
        assumptions, body = context.args, block.body
    local = body[:-1]
    for node in [*nodes,*local]:
        require(isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name),
                "Before the theorem, use one named assignment per line. The only strings allowed on their own are "
                "a docstring at the top of the file and one at the start of the theorem.")
        name = node.targets[0].id
        require(NAME.fullmatch(name) and name not in definitions
                and name not in {"unknown","exact","use","abs","sqrt","change","integral","given","show","lasts","happens","joined","reaches",
                                 "tells","ending","says","sorry","stated","theorem","pi","quantity"},
                "Use distinct, plain variable names that do not shadow Totum constructs.")
        require(all(ref.id in definitions or ref.id in {"unknown","exact","use","abs","sqrt","change","integral","pi","ending","says"}
                    for ref in ast.walk(node.value) if isinstance(ref, ast.Name)),
                "Define each formula before it is used.")
        definitions[name] = node.value

    require(body and isinstance(body[-1], ast.Return), "Return the formal goal directly from the theorem.")
    returned = body[-1].value
    # Several goals are joined with `and`: `return show(a) and show(b)`. A proof shows each of them.
    calls = returned.values if isinstance(returned, ast.BoolOp) and isinstance(returned.op, ast.And) else [returned]
    require(all(isinstance(c, ast.Call) for c in calls), "Return the formal goal directly from the theorem.")
    require(len(calls) <= MAX_GOALS, f"State at most {MAX_GOALS} goals.")
    return theorem.name, nodes, local, definitions, assumptions, example, instance, returned, calls


def dependencies(nodes, definitions):
    """Walk the goal and the assignments it actually uses."""
    visited = set()
    pending = list(nodes)
    while pending:
        for ref in ast.walk(pending.pop()):
            yield ref
            if isinstance(ref, ast.Name) and ref.id in definitions and ref.id not in visited:
                visited.add(ref.id)
                pending.append(definitions[ref.id])


def uses_library(node, definitions, program, functions):
    for part in dependencies([node], definitions):
        if isinstance(part, ast.Attribute) and part.attr in functions and isinstance(part.value, ast.Name):
            module = definitions.get(part.value.id)
            if (isinstance(module, ast.Call) and isinstance(module.func, ast.Name) and module.func.id == "use"
                    and len(module.args) == 1 and string(module.args[0]) == program):
                return True
    return False


# --- The laws that a goal calls, without the rest of the library -----------------------------------------------
#
# `use("kinetics")` runs the whole program and every program under it: each theorem, and each formula tried again
# against its simulation. For most of LIBRARY that takes from 14 seconds to 5 minutes, and a check has 15 seconds, so a
# goal on kinetics, gases or orbits could never pass. Rendering a goal proves nothing: it needs the formulas only.
# So a goal gets the statements of the pinned library that its laws are built from, run by totum as they are written, and
# the theorems and trials beside them are left out. The release's own tests run those, and the judges run the whole
# library on every answer.


class NotCut(Exception):
    """A library program is written in a way that the reader below does not follow, so it has to run whole."""


def bound_names(node):
    """The names that one top-level statement of a library program defines."""
    if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
        return {node.name}
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return {(one.asname or one.name).split(".")[0] for one in node.names}
    return {ref.id for ref in ast.walk(node) if isinstance(ref, ast.Name) and isinstance(ref.ctx, ast.Store)}


def used_program(node):
    """The program in `use("orbits")`, or None for any other expression."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "use":
        if len(node.args) != 1 or node.keywords or not (isinstance(node.args[0], ast.Constant) and type(node.args[0].value) is str):
            raise NotCut("a program named in another way than use(\"name\")")
        return node.args[0].value
    return None


class Program:
    """The top-level statements of a library program: what each defines, what it reads, and what it asks of others."""

    def __init__(self, name):
        self.path = library._resolve_use(name, None)
        self.lines = self.path.read_text(encoding="utf-8").splitlines(keepends=True)
        self.body = ast.parse("".join(self.lines)).body
        self.programs = {}
        # A bare `use("sources")` or `source(...)` puts citations in totum's register, which any number may name.
        self.registers = {at: used_program(node.value) for at, node in enumerate(self.body)
                          if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                          and isinstance(node.value.func, ast.Name) and node.value.func.id in ("use", "source")}
        for node in self.body:
            if isinstance(node, ast.Assign) and (used := used_program(node.value)):
                for target in node.targets:
                    if not isinstance(target, ast.Name):
                        raise NotCut("a program that has no plain name")
                    self.programs[target.id] = used
        self.binds = [bound_names(node) for node in self.body]
        self.reads = [{ref.id for ref in ast.walk(node) if isinstance(ref, ast.Name)} for node in self.body]
        last = 0
        for node in self.body:
            if self.first_line(node) <= last:
                raise NotCut("two statements on one line")
            last = node.end_lineno

    @staticmethod
    def first_line(node):
        return min([node.lineno, *(mark.lineno for mark in getattr(node, "decorator_list", ()))])

    def cut(self, wanted):
        """The statements that the wanted names rest on, by their place in the file. None wants every statement."""
        if wanted is None:
            return list(range(len(self.body)))
        kept, known, pending = set(self.registers), set(), set(wanted)
        while pending:
            known |= pending
            fresh = {at for at in range(len(self.body)) if at not in kept and self.matters(at, known)}
            kept |= fresh
            pending = {name for at in fresh for name in self.reads[at] | self.binds[at]} - known
        return sorted(kept)

    def matters(self, at, known):
        """Whether a statement defines one of the known names, or changes what one holds, as in `_sets.append(...)`."""
        node = self.body[at]
        if self.binds[at] & known:
            return True
        if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom, ast.Assert)):
            return False
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            return False
        for ref in ast.walk(node):
            inner = None
            if isinstance(ref, (ast.Attribute, ast.Subscript)) and isinstance(ref.ctx, (ast.Store, ast.Del)):
                inner = ref.value
            elif isinstance(ref, ast.Call) and isinstance(ref.func, ast.Attribute) and isinstance(node, ast.Expr):
                inner = ref.func.value
            while isinstance(inner, (ast.Attribute, ast.Subscript)):
                inner = inner.value
            if isinstance(inner, ast.Name) and inner.id in known and inner.id not in self.programs:
                return True
        return False

    def asks(self, places):
        """What these statements take from other programs: {program: names}, or None for all of it."""
        asked = {self.registers[at]: None for at in places if self.registers.get(at)}
        for at in places:
            node = self.body[at]
            if at in self.registers:
                continue
            if isinstance(node, ast.Assign) and (used := used_program(node.value)):
                asked.setdefault(used, set())
                continue
            aliases = dict(self.programs)
            # `p = _particles` inside a function is one more name for the same program.
            for part in ast.walk(node):
                if isinstance(part, ast.Assign) and isinstance(part.value, ast.Name) and part.value.id in self.programs:
                    for target in part.targets:
                        if not isinstance(target, ast.Name):
                            raise NotCut("a program that has no plain name")
                        aliases[target.id] = self.programs[part.value.id]
            plain = {id(part.value) for part in ast.walk(node)
                     if isinstance(part, ast.Attribute) or (isinstance(part, ast.Assign) and isinstance(part.value, ast.Name))}
            for part in ast.walk(node):
                if used_program(part) and id(part) not in plain:
                    raise NotCut("a program loaded inside a statement")
                if isinstance(part, ast.Name) and part.id in aliases and isinstance(part.ctx, ast.Load) and id(part) not in plain:
                    raise NotCut("a program handed on whole")
                if isinstance(part, ast.Attribute):
                    # `_orbits.orbit_speed`, or `use("constants").gravity` in one go.
                    named = aliases.get(part.value.id) if isinstance(part.value, ast.Name) else used_program(part.value)
                    if named and asked.setdefault(named, set()) is not None:
                        asked[named].add(part.attr)
        return asked

    def text(self, places):
        """The source with every other line blank, so that a line keeps its number."""
        kept = set()
        for at in places:
            kept.update(range(self.first_line(self.body[at]), self.body[at].end_lineno + 1))
        return "".join(line if number in kept else "\n" for number, line in enumerate(self.lines, 1))


@functools.lru_cache(maxsize=256)
def cut_programs(laws):
    """The library programs behind these laws, each cut to what the laws rest on: {path: totum's result}.
    Empty when one of them cannot be cut: then `use` runs the library whole, as before."""
    wanted, programs, places, below = {name: set(functions) for name, functions in laws}, {}, {}, {}
    try:
        pending = list(wanted)
        while pending:
            name = pending.pop()
            programs[name] = programs.get(name) or Program(name)
            places[name] = programs[name].cut(wanted[name])
            asked = programs[name].asks(places[name])
            below[name] = set(asked)
            for other, names in asked.items():
                before = wanted.get(other, set())
                wanted[other] = None if names is None or before is None else before | names
                if other not in places or wanted[other] != before:
                    pending.append(other)
        order = []
        while len(order) < len(places):
            ready = [name for name in sorted(places) if name not in order and below[name] <= set(order)]
            if not ready:
                raise NotCut("programs that use each other in a circle")
            order += ready
        results = {}
        with only_these(results):
            for name in order:
                path = programs[name].path
                results[path] = checker.check(programs[name].text(places[name]), str(path))
                library._checked[path] = results[path]
                if not results[path].ok:
                    raise NotCut("a part that does not run on its own")
        return results
    except NotCut:
        return {}


@contextlib.contextmanager
def only_these(results):
    """`use` finds these results while the block runs. What totum had checked whole comes back afterwards."""
    whole = dict(library._checked)
    library._checked.clear()
    library._checked.update(results)
    try:
        yield
    finally:
        library._checked.clear()
        library._checked.update(whole)


def called_laws(program):
    """The library functions that a goal names, as ((program, (functions...)), ...)."""
    names, called = {}, {}
    root = ast.parse(program)
    for node in ast.walk(root):
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
                and node.value.func.id == "use" and len(node.value.args) == 1 and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value.args[0], ast.Constant) and node.value.args[0].value in LIBRARY):
            names[node.targets[0].id] = node.value.args[0].value
            called.setdefault(node.value.args[0].value, set())
    for node in ast.walk(root):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in names:
            program_name = names[node.value.id]
            if node.attr in LIBRARY[program_name]:
                called[program_name].add(node.attr)
    return tuple(sorted((name, tuple(sorted(functions))) for name, functions in called.items()))


def check(program, topic):
    program = read(program)
    laws = called_laws(program)
    parts = {} if all(library._resolve_use(name, None) in library._checked for name, _ in laws) else cut_programs(laws)
    with only_these(parts) if parts else contextlib.nullcontext():
        return check_goal(program, topic)


def check_goal(program, topic):
    theorem, nodes, local, definitions, assumptions, example, instance, returned, calls = parse(program)
    require_readable_strings(program)
    require(all(isinstance(call.func, ast.Name) and call.func.id in ("show","lasts","happens","joined","reaches","tells")
                for call in calls), "State the goal with show, lasts, happens, joined, reaches or tells.")
    needed = {ref.id for ref in dependencies([*assumptions, *example, *instance, *calls], definitions)
              if isinstance(ref, ast.Name) and ref.id in definitions}
    require(needed == definitions.keys(), "Remove unused model definitions.")
    model = Goal(definitions)
    parts = evaluate(model, nodes, local, assumptions, calls, example, instance=instance)
    statements = [canonical_goal(theorem, data) for data in parts]
    require(all(s is not None for s in statements), "Use supported exact formulas in the open goal.")
    require(len(set(statements)) == len(statements), "State each goal once.")
    # The parts are sorted, so the statement does not depend on the order they are written or proved in.
    statement = "\n".join(sorted(statements))
    require(len(statement.encode()) <= MAX_STATEMENT_BYTES,
            f"The rendered goal is too long: keep it to {MAX_STATEMENT_BYTES // 1024} KiB.")
    if topic == "astronomy":
        for data, call in zip(parts, calls):
            check_astronomy(theorem, data, model, nodes, local, assumptions, call, example)
    # The goal stays code, in a function that nothing calls, and the theorem holds only the sorry.
    # Since totum 0.6.0 (ADR 67) a theorem that reads an unknown and shows nothing is refused, even
    # when it returns sorry(...), so the old starter (given and the goal inside the theorem) no longer ran.
    goal = f"{theorem}_goal"
    require(goal not in definitions and all(goal not in {t.id for t in ast.walk(n) if isinstance(t, ast.Name)}
                                            for n in nodes), f"Do not name anything {goal}.")
    comment = "".join(text for word, text in (("joined", JOINED_COMMENT), ("tells", TELLS_COMMENT))
                      if any(call.func.id == word for call in calls))
    says_more = SAYS_MORE_COMMENT.format(", ".join(sorted(model.says_more))) if model.says_more else ""
    # The notes on a law, longest first. The first that fits is kept, as a note must not refuse a goal by its length.
    law_comments = [says_more + DROP_USE_COMMENT, says_more, ""] if says_more else [""]
    # The starter is the author's own text, so the comments stay. What is published must be what was checked:
    # its code has to be the code of the old, rebuilt-from-the-tree starter, whatever the text around it.
    # Totum's stated block accepts show and tells, but rejects a law's extra range statement.
    runnable = bool(instance) and not model.says_more and all(call.func.id == "show" for call in calls)
    for law_comment in law_comments:
        starter = stated_starter(program) if runnable else kept_starter(program, goal, comment + law_comment)
        if len(starter.encode()) <= MAX_STARTER_BYTES:
            break
    require(len(starter.encode()) <= MAX_STARTER_BYTES,
            f"The published goal would be over {MAX_STARTER_BYTES // 1024} KiB: shorten the comments, or write a body "
            "that shares a line with its colon on lines of its own, with less indent.")
    require_same_code(starter, stated_reference(program) if runnable
                      else unparsed_starter(theorem, goal, nodes, local, assumptions, example, returned))
    require_no_encoding(starter)
    constructs = {*(call.func.id for call in calls), *model.constructs}
    if assumptions:
        constructs.add("given")
    goal_inputs = [*assumptions]
    for call in calls:
        goal_inputs.extend(call.args)
        goal_inputs.extend(kw.value for kw in call.keywords if kw.arg != "example")
    library_calls = set()
    for node in dependencies(goal_inputs, definitions):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            module = definitions.get(node.func.value.id)
            if isinstance(module, ast.Call) and isinstance(module.func, ast.Name) and module.func.id == "use":
                library_calls.add(f"{string(module.args[0])}.{node.func.attr}")
    return {"theorem":theorem,"statement":statement,"starter":starter,"constructs":sorted(constructs),
            "instance":instances(calls, instance), "library":sorted(library_calls & model.constructs)}


def unparsed_starter(theorem, goal, nodes, local, assumptions, example, returned):
    """The starter as it was before comments were kept, rebuilt from the syntax tree. Its code is the reference."""
    starter = "\n".join(["from totum import *","", *(ast.unparse(n) for n in nodes),"","",
                         f"def {goal}():",
                         f"    \"\"\"What {theorem} has to show. Move this body into the theorem and prove it there.\"\"\""])
    indent = "    "
    if assumptions:
        named = f", example=[{', '.join(ast.unparse(n) for n in example)}]" if example else ""
        starter += f"\n    with given({', '.join(ast.unparse(n) for n in assumptions)}{named}):"
        indent *= 2
    for node in local:
        starter += f"\n{indent}{ast.unparse(node)}"
    return starter + f"\n{indent}return {ast.unparse(returned)}\n\n\n{ending(theorem, goal)}"


def ending(theorem, goal):
    return (f"@theorem\ndef {theorem}():\n    # Goal: {goal}() above, with the same given and the same claim.\n"
            f"    # The solver moves the body of {goal} into this theorem and proves it there.\n"
            "    return sorry(\"Prove the formal goal.\")\n")


DIFFERS = ("The goal that would be published differs from the program that was checked, so nothing was published. "
           "Write the theorem as @theorem, then def name(): with an optional docstring and the body under it, and "
           "keep other strings out of the code.")


def code_of(text):
    """A program's syntax tree as a string, without docstrings (the top of the file, each function) and string prefixes."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        raise Invalid(DIFFERS) from None
    for owner, place in list(docstrings(tree)):
        del owner.body[place]
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            node.kind = None
    return ast.dump(tree)


def require_same_code(starter, reference):
    """What is published has to be what was checked: the same syntax tree, once docstrings are left out."""
    require(code_of(starter) == code_of(reference), DIFFERS)


class Source:
    """A program's text with exact positions: ast counts columns in UTF-8 bytes, tokenize in characters."""

    def __init__(self, text):
        self.text = text
        self.lines = text.split("\n")
        self.starts = [0]
        for line in self.lines:
            self.starts.append(self.starts[-1] + len(line) + 1)
        self.tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))

    def at(self, node, end=False):
        """Where a syntax node starts or ends, as an index into the text."""
        line, column = (node.end_lineno, node.end_col_offset) if end else (node.lineno, node.col_offset)
        return self.starts[line - 1] + len(self.lines[line - 1].encode()[:column].decode())

    def where(self, token, end=False):
        line, column = token.end if end else token.start
        return self.starts[line - 1] + column

    def line_end(self, line):
        return self.starts[line] - 1

    def indent(self, line):
        text = self.lines[line - 1]
        return text[:len(text) - len(text.lstrip())]

    def colon_from(self, offset):
        """The index of the first colon token that starts at or after this place in the text."""
        return next(i for i, t in enumerate(self.tokens)
                    if t.type == tokenize.OP and t.string == ":" and self.where(t) >= offset)

    def def_of(self, theorem):
        """The index of the def token of the theorem."""
        return next(i for i, t in enumerate(self.tokens)
                    if t.type == tokenize.NAME and t.string == "def" and self.where(t) == self.at(theorem))

    def opens_a_block(self, colon):
        """Whether the colon ends its line, so that its body starts on a line of its own."""
        return next(t for t in self.tokens[colon + 1:] if t.type != tokenize.COMMENT).type == tokenize.NEWLINE


def own_lines(program):
    """The program, with a body that starts on the line of its colon (def f(): return x) put on lines of its own."""
    source = Source(program)
    theorem = ast.parse(program).body[-1]
    tries = [(source.colon_from(source.where(source.tokens[source.def_of(theorem)])), theorem.body, "    ")]
    for node in theorem.body:
        if isinstance(node, ast.With):
            colon = source.colon_from(source.at(node.items[0].context_expr, end=True))
            tries.append((colon, node.body, source.indent(node.lineno) + "    "))
    for colon, statements, indent in tries:
        if not source.opens_a_block(colon):
            last = statements[-1]
            lines = [indent + program[source.at(n):source.at(n, end=True)] for n in statements]
            # What follows the last statement on its line (a comment) stays after it.
            lines[-1] += "".join("  " + t.string for t in source.tokens if t.type == tokenize.COMMENT
                                 and t.start[0] == last.end_lineno and source.where(t) >= source.at(last, end=True))
            return (program[:source.where(source.tokens[colon], end=True)] + "\n" + "\n".join(lines)
                    + program[source.line_end(last.end_lineno):])
    return program


JOINED_COMMENT = ("# The empty list in joined([], ...) is where your theorems go: prove each step in a theorem\n"
                  "# above, then name them there, as in joined([step_one, step_two], ...).\n")


TELLS_COMMENT = ("# The goal has the answers, and no method. Give your own in method=..., with begins, keeps, counts_down\n"
                 "# and by if it goes on. Prove what each answer says in theorems above, and name them in because.\n")


# A theorem states all that it shows, and the judges take only a proof that states the goal and nothing else.
SAYS_MORE_COMMENT = ("# In the theorem, write out the formula of {} instead of calling it. With the call,\n"
                     "# totum also states that the law is in its range, and then the proof states more than the goal.\n")


# The import is left with nothing to do once the formula is written out, and it can cost half of an answer's CPU limit.
DROP_USE_COMMENT = ("# Then take away its use(...) if nothing else calls it: totum checks the whole program it loads,\n"
                    "# and the judges count that time as the answer's.\n")


STATED_HINT = "# Prove it: take away this with stated(...), and let show(...) have its proof (using=[...] if it needs help)."


def with_import(program):
    """The program with totum's import first, as every starter has it."""
    if any(isinstance(n, ast.ImportFrom) for n in ast.parse(program).body[:2]):
        return program
    return "from totum import *\n\n" + program


def return_suite(theorem):
    """The suite whose final statement returns the goal."""
    last = theorem.body[-1]
    return last.body if isinstance(last, ast.With) else theorem.body


def stated_starter(program):
    """The starter of a goal that has an instance: the author's own text, with its return stated and not proved.

    Totum runs it. The instance in @theorem(example=[...]) is checked against the assumptions and the goal, and the
    goal is a gap, as with sorry, that the solver takes away by proving it. Since totum 0.10 a theorem that shows
    nothing or checks no instance fails, so a starter with no instance would not run.
    """
    text = own_lines(with_import(program))
    source, theorem = Source(text), ast.parse(text).body[-1]
    suite = return_suite(theorem)
    returning = suite[-1]
    start, end = source.starts[returning.lineno - 1], source.line_end(returning.end_lineno)
    indent = source.indent(suite[0].lineno)
    prefix = text[:start]
    if len(suite) > 1 and suite[-2].end_lineno == returning.lineno:
        prefix = text[:source.at(suite[-2], end=True)] + "\n"
    # Only the return's first line sets the suite indentation. Continuation
    # lines can stay as written, including any whitespace inside a string.
    block = indent + "    " + text[source.at(returning):end]
    return (f'{prefix}{indent}{STATED_HINT}\n{indent}with stated("Prove the formal goal."):\n{block}'
            f"{text[end:].rstrip()}\n")


def stated_reference(program):
    """The code that stated_starter has to hold, made from the syntax tree: the program with its return stated."""
    tree = ast.parse(with_import(program))
    theorem = tree.body[-1]
    owner = theorem.body[-1] if isinstance(theorem.body[-1], ast.With) else theorem
    stated = ast.With(items=[ast.withitem(context_expr=ast.Call(func=ast.Name("stated", ast.Load()),
                                                                 args=[ast.Constant("Prove the formal goal.")], keywords=[]))],
                      body=[owner.body[-1]])
    owner.body[-1] = stated
    return ast.unparse(ast.fix_missing_locations(tree))


def instances(calls, instance):
    """What checks an instance in each goal: show has the theorem's exact case; a motion has the start it names."""
    found = []
    for call in calls:
        word = call.func.id
        if word == "show" and instance:
            found.append("show: the theorem example meets the assumptions and the goal")
        elif word == "reaches":
            found.append("reaches: the starting box and the path from it")
        elif any(kw.arg == "example" for kw in call.keywords):
            found.append(f"{word}: the example start meets the assumptions, the start and throughout")
    return found


TOPIC_LAWS = {
    # A law of the library for each topic, named in the refusal. test_every_named_law_is_enabled keeps these true.
    "physics": ["mechanics.kinetic_energy", "electrostatics.force_exact", "fluids.reynolds"],
    "chemistry": ["kinetics.rate", "kinetics.half_life_second_order", "thermodynamics.gibbs_change"],
    "astronomy": ["orbits.orbit_speed", "interacting_bodies.gravity", "spacetime.interval"],
    "quantum": ["light.photon_energy", "matter_waves.wavelength", "physical_qubits.pulse_time"],
}


def accept(program, topic):
    """check, and the two rules that make a formalization worth publishing: it checks an instance, and it builds on
    the library. A goal that totum could not run on one exact case, or that calls no law, says nothing a number
    could not (team#274)."""
    result = check(program, topic)
    calls = parse(program)[-1]
    for call in calls:
        word = call.func.id
        if word == "show":
            require(len(result["instance"]) >= 1 and any(i.startswith("show:") for i in result["instance"]),
                    "Give the goal one exact instance, as @theorem(example=[x == 2, ...]). Totum checks it against "
                    "your assumptions and the goal, so a goal that is false there, or an assumption no case meets, is refused.")
        elif word != "reaches":
            require(any(kw.arg == "example" for kw in call.keywords),
                    f"Give {word} an example start that meets the assumptions, as {word}(..., example=[x == 0, ...]).")
    laws = ", ".join(TOPIC_LAWS.get(topic, TOPIC_LAWS["physics"]))
    require(result["library"],
            f"Build the goal on a law of the library, not on inline formulas or rates: load a program with "
            f'use("...") and call one of its functions. For {topic}: {laws}.')
    return result


def kept_starter(program, goal, comment):
    """The starter made from the author's own text: the lines before the theorem as they are, the goal function (the
    theorem's body as it is) and the sorry. The code in it is checked against the syntax tree by require_same_code."""
    text = own_lines(program)
    source, root = Source(text), ast.parse(text)
    theorem = root.body[-1]
    header = source.def_of(theorem)
    decorator = max(i for i in range(header) if source.tokens[i].type == tokenize.OP and source.tokens[i].string == "@")
    colon = source.colon_from(source.where(source.tokens[header]))
    line = source.tokens[colon].start[0]
    first, last = theorem.body[0], theorem.body[-1]
    body_start, body_end = source.starts[line], source.line_end(last.end_lineno)
    body = text[body_start:body_end]
    if comment:
        # What the goal leaves open is not a mistake: it does not know which theorems the proof builds on.
        returning = last.body[-1] if isinstance(last, ast.With) else last
        at = source.starts[returning.lineno - 1]
        # Comment lines can use less indentation without changing the Python code.
        indent = source.indent(returning.lineno)[:8]
        body = (text[body_start:at] + "".join(f"{indent}{c}\n" for c in comment.splitlines())
                + text[at:body_end])
    prefix = text[:source.starts[source.tokens[decorator].start[0] - 1]]
    if not any(isinstance(n, ast.ImportFrom) for n in root.body[:2]):
        prefix = "from totum import *\n\n" + prefix
    if prefix.rstrip("\n").rsplit("\n", 1)[-1].lstrip()[:1] not in ("", "#"):
        prefix = prefix.rstrip("\n") + "\n\n\n"
    # A comment between @theorem and def, or inside the def line, is moved above the goal function.
    comments = "".join(t.string + "\n" for t in source.tokens[decorator:colon] if t.type == tokenize.COMMENT)
    docstring = "" if is_docstring(first) else (
        f'{source.indent(first.lineno)}"""What {theorem.name} has to show. Move this body into the theorem and prove it there."""\n')
    return (f"{prefix}{comments}def {goal}():{text[source.where(source.tokens[colon], end=True):source.line_end(line)].rstrip()}\n"
            f"{docstring}{body}{text[body_end:].rstrip()}\n\n\n{ending(theorem.name, goal)}")


def evaluate(model, nodes, local, assumptions, calls, example=(), check_example=True, instance=()):
    """The statement data of each goal in calls, all under the same assumptions and definitions.

    The examples are read and checked once, on the model as written. The astronomy check evaluates a
    changed model only to compare targets, so it passes check_example=False and they are not read there:
    on that model an example may not even be defined (it may divide by zero).
    """
    # Top-level definitions run before the assumptions in a real Totum program.
    for node in nodes:
        word = node.value.func.id if isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name) else ""
        if word in ("ending", "says"):  # No formula, but the formulas in it have to have a value here too.
            getattr(model, word)(node.value)
        else:
            model.get(node.targets[0].id)
    exact_case = read_example(model, instance) if check_example else []
    # Module definitions and the decorator example run outside the theorem.
    model.says_more.clear()
    given = read_assumptions(model, assumptions)
    # Read before the check below: given runs before the theorem's own lines, so its example
    # cannot use a name defined there either.
    named = read_example(model, example) if check_example else []
    require(all(node.targets[0].id not in model.values for node in local),
            "Define assumptions and the example using the model variables above the theorem.")
    require(all(prover._is_defined(c.of) for c in given), "Give assumptions that are defined.")
    if example and check_example:
        # The check totum's given makes, so a goal passes here exactly when its given opens there.
        require(meets(named, given), "The example does not meet every assumption in given.")
    parts = []
    for call in calls:
        before, own = len(prover._now.given), None
        prover._now.given.extend(given)
        try:
            table, data, kind = goal_data(model, call, given)
            if exact_case and kind == "show":
                # The check totum's theorem(example=...) makes: the case meets the assumptions, then the goal holds.
                matched, failure = prover._instance_counterexample(exact_case, given, data["always"])
                require(matched, "The theorem example does not meet every assumption in given.")
                require(failure is None, f"The theorem example is a counterexample to the goal: {failure}.")
            own = next((kw.value for kw in call.keywords if kw.arg == "example"), None)
            if own is not None and check_example:
                require(isinstance(own, (ast.List, ast.Tuple)) and own.elts,
                        f"Give the example of {kind} as a list such as example=[x == 2, y == 1].")
                state = read_example(model, own.elts)
        finally:
            del prover._now.given[before:]
        counted = data.pop("counted", [])
        start, throughout = list(data.get("start", ())), list(data.get("throughout", ()))
        # The search for a case depends on the order of its claims, so search them in totum's order:
        # lasts asks for throughout, then always and never_falls; joined asks for start, then throughout (#86).
        starting = throughout + start if kind == "lasts" else start + throughout
        premises = list(data.get("given", ())) + starting
        if own is not None:
            # A motion's own example names a state at its start, which meets what is given and what the
            # motion starts from and keeps throughout, as totum asks of it. For happens it is also a state
            # before the goal is met: totum adds the goal's opposite before it checks the example.
            before_goal = [claim.opposite() for claim in data.get("goal", ())] if kind == "happens" else []
            require(not check_example or meets(state, [*given, *starting, *before_goal]),
                    f"The example of {kind} does not meet the assumptions, start and throughout"
                    + (", or the goal is already met there." if before_goal else "."))
            # A state where the goal is not met, and counts_down is below zero or falls slower than by, is one
            # that no proof of happens can get past: the goal is false as stated (#97).
            require(not check_example or not any(
                countdown_fails(state, [*given, *starting, *before_goal], claim) for claim in counted),
                    "At the example of happens, where the goal is not met, counts_down has to be at least zero and "
                    "fall at a rate of at least by. It does not, so no proof can show this goal. Choose another "
                    "counts_down and by, or check the example.")
            premises = []
        # The example already met the assumptions. What a motion adds at its start is searched for, with
        # the 5000 tries totum gives it, so a goal is not refused here for luck that totum would have.
        if not (kind == "reaches" or not premises or (example and not starting)):
            found = prover._a_case(premises, 5000)
            if found is None:
                # Random search found no case. Try the given-level example values.
                example_ok = False
                if example:
                    try:
                        example_ok = meets(named, premises)
                    except Invalid:
                        pass
                if not example_ok:
                    raise Invalid(
                        "No consistent case was found for the assumptions and starting conditions. If there is one, "
                        + (f"name it with {kind}(..., example=[x == 2, ...])." if starting
                           else "name it with given(..., example=[x == 2, ...])."))
        if kind == "show" and check_example:
            # totum names a case where a claim of show is false, if a short search finds one. Such a goal is
            # false as stated, and no answer could ever prove it, so it is refused before it is published.
            for claim in data["always"]:
                false = [*data["given"], claim.opposite()]
                case = prover._a_case(false)
                if case is None:  # A case without unknowns is empty, and still a case.
                    case = a_case_near(named, false)
                require(case is None,
                        f"The goal is false as stated: '{claim}' fails in a case that meets every assumption. Add the "
                        "assumption that rules this case out, or correct the claim. The case: "
                        f"{prover._spoken(case) if case else 'any numbers'}.")
        for field in ("given", "always", "start", "throughout", "goal"):
            data[field] = [table.claim(claim) for claim in data.get(field, ())]
        if "endings" in data:
            data["endings"] = [written_ending(table, one) for one in data["endings"]]
        data["atoms"] = table.data()
        parts.append(data)
    return parts


def written_ending(table, ending):
    """An answer of a method as a certificate has it."""
    says = [{"each": [table.name(one) for one in part["each"]],
             "goal": [table.claim(claim) for claim in part["goal"]],
             "always": [table.claim(claim) for claim in part["always"]]} for part in ending["says"]]
    return {"name": ending["name"], "some": [table.name(one) for one in ending["some"]], "says": says}


def read_assumptions(model, nodes):
    """The claims of given. A number may carry its unit here, so a sourced range can be stated."""
    model.measured = True
    try:
        return model.claims(nodes)
    except ChemError as error:
        raise Invalid(f"Fix the assumptions: {error}.") from None
    finally:
        model.measured = False


# What a_case_near multiplies a number of the example by.
NEARBY = tuple(Fraction(number) for number in ("1/4", "1/2", "3/4", "5/4", "2", "4", "0", "-1"))


def a_case_near(example, claims, tries=400):
    """A case of all these claims that is close to the author's example, if this many tries find one.

    totum draws each number on its own, which rarely meets several equalities at once. The example already meets
    those in given. So move one to three of its numbers, then work another out of each equality that no longer holds.
    totum judges the case that comes out, exactly, so how it was found does not matter."""
    names = {name.number: name for name in prover._unknowns_in([claim.of for claim in [*claims, *example]])}
    if not example or not all(prover._is_ordinary_name(name) for name in names.values()):
        return None
    # A number that the example leaves out is in no assumption, so it may start anywhere.
    start = {x: Fraction(1) for x in names}
    for claim in example:
        for x, times, rest in prover_core._settled([claim], set(names)):
            if set(claim.of.top) <= {((x, 1),), ()}:
                start[x] = -prover_core._at(rest, start) / prover_core._at(times, start)
    equalities = []
    for claim in claims:
        top = claim.of.top
        about = {x for monomial in top for x, _ in monomial}
        if claim.kind == "==" and about <= names.keys():
            # Each name that the equality has only to the first power: what it is times, and the rest.
            ways = [(x, {prover.take_out(m, ((x, 1),)): n for m, n in top.items() if x in dict(m)},
                     {m: n for m, n in top.items() if x not in dict(m)})
                    for x in sorted(about) if all(dict(m).get(x, 0) <= 1 for m in top)]
            equalities.append((top, ways))
    chance = random.Random(0)
    for _ in range(tries):
        case = dict(start)
        held = set(chance.sample(sorted(names), min(len(names), chance.randint(1, 3))))
        for x in held:
            case[x] *= chance.choice(NEARBY)
        for _ in equalities:
            broken = next((ways for top, ways in equalities if prover_core._at(top, case)), [])
            ways = [way for way in broken if way[0] not in held and prover_core._at(way[1], case)]
            if not ways:
                break
            x, times, rest = chance.choice(ways)
            case[x] = -prover_core._at(rest, case) / prover_core._at(times, case)
            held.add(x)
        if (all(prover_core._in_bounds(names[x], value) for x, value in case.items())
                and prover_core._keeps_whole(case) and prover._is_met(claims, case)):
            return case
    return None


def read_example(model, nodes):
    """The claims of an example. Only there may a number carry its unit, as in quantity("7 m")."""
    if not nodes:
        return []
    model.measured = True
    try:
        return model.claims(nodes)
    except ChemError as error:
        raise Invalid(f"Fix the example: {error}.") from None
    finally:
        model.measured = False


def meets(example, claims):
    """Whether the example is a case of all these claims, judged as totum judges an example."""
    before = prover._now.given[:]
    prover._now.given.extend(claims)
    try:
        return prover._has_a_case(example)
    except ChemError as error:
        raise Invalid(f"Fix the example: {error}.") from None
    finally:
        prover._now.given[:] = before


def countdown_fails(example, premises, claim):
    """Whether the example establishes a failed countdown condition."""
    try:
        return not meets(example, [*premises, claim])
    except Invalid:
        # This condition needs another number. Read the exact case that met the premises.
        case = prover._case_for_example(example, premises)
        if case is None:
            return False
        values = {name: prover._formula(value) for name, value in case.items()}

    # Ask whether the condition fails for every value of the remaining names. Treat those
    # names as moving so their initial bounds cannot be used for a countdown at a later time.
    moving = prover._now.moving
    prover._now.moving |= {name.number for name in prover._unknowns_in([claim.of])} - values.keys()
    try:
        remaining = prover._replaced(claim.of, values)
        opposite = prover.Claim(remaining, claim.kind).opposite()
        return opposite.proof(quickly=True) is not None
    except ChemError:
        return False
    finally:
        prover._now.moving = moving


def check_astronomy(theorem, data, model, nodes, local, assumptions, call, example=()):
    """Require a selected physics result to change the symbolic target of the goal."""
    kind = call.func.id
    definitions = model.definitions
    rate_nodes = [call.args[-1]] if kind != "show" else [
        node.args[1] for node in dependencies([call], definitions) if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name) and node.func.id == "change" and len(node.args) == 2
    ]
    candidates = set()
    if any(uses_library(rate, definitions, "interacting_bodies", {"gravity"}) for rate in rate_nodes):
        candidates.add("interacting_bodies.gravity")
    if kind == "show":
        for program in ("orbits", "spacetime", "curved_spacetime"):
            candidates.update(f"{program}.{name}" for name in LIBRARY[program]
                              if uses_library(call, definitions, program, {name}))
    original = astronomy_target(theorem, data)
    for candidate in sorted(candidates & model.constructs):
        [changed] = evaluate(Goal(definitions, perturb=candidate), nodes, local, assumptions, [call], example,
                             check_example=False)
        target = astronomy_target(theorem, changed)
        if target is not None and original != target:
            return
    raise Invalid("Use Totum's gravity model in the rates, or an orbits or spacetime formula in the analytical goal.")


def astronomy_target(theorem, data):
    if data["rule"] == "tells":  # Its start is part of what it asks: without one it says nothing.
        return canonical_goal(theorem, {**data, "given": []})
    return canonical_goal(theorem, {**data, "given": [], "start": [], "throughout": []})


def goal_data(model, call, given):
    kind = call.func.id
    if kind == "show":
        require(len(call.args) == 1 and not call.keywords, "Give show one comparison.")
        [goal] = model.claims(call.args)
        require(prover._unknowns_in([goal.of]), "The conclusion must constrain an unknown.")
        table = witness._Table()
        data = {"rule":"numbers", "given":given, "always":[goal]}
    else:
        table, data = model.motion(call,given)
    return table, data, kind


COULD_NOT_READ = "Totum could not read the goal. Check the syntax, units and comparisons in the model."
# The API refuses a checker error over 500 bytes (pol-golang-backend CompleteFormalization).
MAX_ERROR_BYTES = 480
# Two traps that totum's own words name without saying the fix (team#92: the pipeline's repair model met both
# on 18 Dec, and was told only COULD_NOT_READ, so it could not fix them).
UNIT_HINT = ' Write the parts of a unit with spaces, as "J s", "kg m^2 s^-1" or "W m^-2", not with * or a dot.'
ORDER_HINT = (" Lines above the theorem are read before its with given(...): put a formula that needs an assumption,"
              " such as a square root or a division by an unknown, inside the theorem.")


def unreadable(error):
    """The refusal for a goal totum could not read: totum's own words when it said why, and the fix for a known
    trap. Python's and the prover's internals (TypeError, LookupError, ...) keep the plain sentence."""
    if isinstance(error, SyntaxError):
        said = f"Python could not read line {error.lineno}: {error.msg}" if error.lineno else ""
        hint = ""
    elif isinstance(error, ChemError):
        said = " ".join(str(error).split())
        hint = UNIT_HINT if "in the unit" in said else ORDER_HINT if "does not hold in every case" in said else ""
    else:
        return COULD_NOT_READ
    if not said:
        return COULD_NOT_READ
    head = "Totum could not read the goal: "
    room = MAX_ERROR_BYTES - len((head + "." + hint).encode("utf-8"))
    if len(said.encode("utf-8")) > room:
        return head + said.encode("utf-8")[: room - 3].decode("utf-8", "ignore") + "..." + hint
    return head + said.rstrip(".") + "." + hint


def main():
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    try:
        result = accept(job["program"],job["topic"])
    except Invalid as error:
        # A refusal can quote a counterexample of any length, and the API refuses an error over its limit.
        result = {"error":str(error).encode("utf-8")[:MAX_ERROR_BYTES].decode("utf-8", "ignore")}
    except (ChemError, certificates.Refused, SyntaxError, TypeError, ValueError, ArithmeticError, LookupError, AttributeError, RecursionError, MemoryError) as error:
        result = {"error":unreadable(error)}
    result = json.dumps({"lease": job["lease"], **result})
    if sys.argv[2] == "-":
        print(result)
    else:
        Path(sys.argv[2]).write_text(result, encoding="utf-8")


if __name__ == "__main__":
    main()
