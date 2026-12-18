"""Read a declarative Totum goal and render its statement without attempting its proof."""

import ast
import json
import operator
import re
import sys
from fractions import Fraction
from pathlib import Path

from totum import certificates, exact, library, pi, prover, quantity, sqrt, witness
from totum.orbits import _check_goal, _has_a_state, _how_long
from totum.errors import ChemError

from goal_statement import canonical_goal

NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")
DISPLAY_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?: [A-Za-z0-9_]+)*")
ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
COMPARISONS = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
               ast.Eq: operator.eq, ast.NotEq: operator.ne}
# The library functions an open goal may call. Each one, given unknowns, returns an exact formula, so the
# statement can be rendered without running anything; a function that simulates, samples or needs a decimal
# constant inside (orbits.orbit_period multiplies by a decimal 2 pi) cannot state a goal for every case, and
# the renderer has no exact form for exp, log or sin, so laws written with them (first-order decay, Beer's law,
# Snell's law) are left out.
# test_formalize.test_every_enabled_function_renders_a_goal calls each one through check().
LIBRARY = {
    # Motion and gravity
    "interacting_bodies": {"body", "gravity", "spring", "energy_of_motion"},
    "mechanics": {"fall_time", "kinetic_energy", "momentum", "work", "rest_energy"},
    "guided_motion": {"atwood_acceleration", "atwood_with_pulley"},
    "rubbing": {"critical_damping", "damping_rate", "driven_amplitude", "natural_frequency", "quality_factor"},
    "orbits": {"orbit_period", "orbit_speed", "escape_speed", "two_body_period"},
    "tides": {"sea_rise"},
    "spacetime": {"interval"},
    "curved_spacetime": {"bend_of_light", "schwarzschild_radius"},
    "distances": {"distance_from_parallax"},
    "expansion": {"redshift"},
    "blast_waves": {"front_pressure", "front_speed"},
    # Fluids, gases, heat
    "fluids": {"pressure_below", "floating_share", "flow_energy", "reynolds", "pressed_force"},
    "gases": {"ideal_gas_volume"},
    "waves": {"liquid_sound_speed"},
    "surfaces": {"curvature", "surface_energy"},
    "heat_flow": {"diffusivity", "rayleigh", "resistance"},
    "convection": {"cooling_time_constant", "prandtl_number", "reynolds_number", "transfer_coefficient"},
    "diffusion": {"forgetting_time", "mean_square", "spread_rate"},
    "statistical_mechanics": {"mean_square_speed", "peak_wavelength"},
    "glasses": {"maxwell_strain", "maxwell_time"},
    "polymers": {"shear_modulus", "youngs_modulus"},
    # Electricity and magnetism
    "electrostatics": {"force", "potential_energy"},
    "magnetism": {"field_of_wire", "field_in_coil", "force_on_charge", "circle_radius"},
    "circuits": {"heat_per_time", "power", "stored_energy"},
    "coils": {"energy_in_coil"},
    "charges_in_fields": {"filter_speed"},
    "conduction": {"conductivity", "drift_speed", "hall_coefficient", "hall_resistance", "hall_voltage"},
    "electromagnetism": {"light_pressure"},
    "magnetic_moments": {"level_energy", "push", "resonance", "turning_round"},
    "noise": {"signal_to_noise", "thermal_noise"},
    # Light and quantum
    "light": {"matter_wavelength", "photon_energy", "photon_momentum", "threshold"},
    "matter_waves": {"wavelength"},
    "optics": {"reflected_share", "sharpest_angle"},
    "polarization": {"glare_angle_tangent"},
    "photon_scattering": {"depth"},
    "physical_qubits": {"turning_rate", "pulse_time"},
    # Chemistry and nuclei
    "kinetics": {"half_life_second_order", "left_second_order"},
    "thermodynamics": {"gibbs_change"},
    "heat_and_pressure": {"helmholtz_change"},
    "electrochemistry": {"cell_gibbs_change"},
    "solutions": {"absorbance"},
    "catalysts": {"michaelis_constant", "saturation", "top_speed"},
    "weak_attractions": {"lennard_jones_energy"},
    "molecular_spectra": {"reduced_mass"},
    "gamma_decay": {"recoil"},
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


# What to do instead, for the arguments of totum's joined that an open goal does not take.
NOT_IN_JOINED = {
    "once": "A claim about one later moment is not supported: say what holds from then on in always.",
    "using": "The solver gives their own helper claims in the proof.",
}


class Invalid(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


class Goal:
    def __init__(self, definitions, perturb=None):
        self.definitions = definitions
        self.values = {}
        self.constructs = set()
        self.names = set()
        self.forces = {}
        self.perturb = perturb
        # True while the example of given is read: only there may a number carry its unit.
        self.example = False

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
                require(isinstance(right, Fraction) and right.denominator == 1 and 0 <= right <= 8,
                        "Use whole powers from zero to eight.")
                return left ** int(right)
            if type(node.op) in ARITHMETIC:
                return ARITHMETIC[type(node.op)](left, right)
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARISONS:
            return COMPARISONS[type(node.ops[0])](self.read(node.left), self.read(node.comparators[0]))
        if isinstance(node, ast.Call):
            return self.call(node)
        raise Invalid("Use named formulas, exact arithmetic, comparisons and supported Totum calls.")

    def call(self, node):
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
                require(self.example and len(node.args) == 1,
                        'Use quantity("7 m") only in example=[...], for an unknown with a unit.')
                return quantity(string(node.args[0]))
            functions = {"abs": abs, "sqrt": sqrt, "change": prover.change}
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
        result = getattr(self.get(node.func.value.id), name)(*(self.read(arg) for arg in node.args))
        construct = f"{program}.{name}"
        self.constructs.add(construct)
        if program == "interacting_bodies" and name in ("gravity", "spring"):
            self.forces[id(result)] = construct
        elif self.perturb == construct:
            return 2 * result
        return result

    def claims(self, nodes):
        values = [self.read(node) for node in nodes]
        require(all(isinstance(value, prover.Claim) for value in values),
                "Write comparisons of unknowns. A constant or Boolean cannot state the goal.")
        return values

    def motion(self, call, given):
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
        start, conclusion, goal = [], [], []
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
                       "throughout":throughout,"goal":goal,**({"at_once":True} if kind == "joined" else {})}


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


def parse(program):
    require(len(program.encode("utf-8")) <= MAX_PROGRAM_BYTES,
            f"The program is too long: keep it to {MAX_PROGRAM_BYTES // 1024} KiB.")
    root = ast.parse(program)
    nodes = root.body[:]
    if nodes and isinstance(nodes[0], ast.ImportFrom):
        header = nodes.pop(0)
        require(header.module == "totum" and header.level == 0 and len(header.names) == 1
                and header.names[0].name == "*", "Use from totum import *.")
    require(nodes and isinstance(nodes[-1], ast.FunctionDef), "Finish with one @theorem.")
    theorem = nodes.pop()
    params = theorem.args
    require(NAME.fullmatch(theorem.name) and not (params.posonlyargs or params.args or params.kwonlyargs
            or params.vararg or params.kwarg or theorem.returns or theorem.type_params)
            and len(theorem.decorator_list) == 1 and isinstance(theorem.decorator_list[0], ast.Name)
            and theorem.decorator_list[0].id == "theorem", "Declare one plain @theorem function with no parameters.")
    definitions = {}
    body = theorem.body[:]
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
                "Before the theorem, use one named assignment per line.")
        name = node.targets[0].id
        require(NAME.fullmatch(name) and name not in definitions
                and name not in {"unknown","exact","use","abs","sqrt","change","given","show","lasts","happens","joined","reaches","sorry","theorem","pi","quantity"},
                "Use distinct, plain variable names that do not shadow Totum constructs.")
        require(all(ref.id in definitions or ref.id in {"unknown","exact","use","abs","sqrt","change","pi"}
                    for ref in ast.walk(node.value) if isinstance(ref, ast.Name)),
                "Define each formula before it is used.")
        definitions[name] = node.value

    require(body and isinstance(body[-1], ast.Return), "Return the formal goal directly from the theorem.")
    returned = body[-1].value
    # Several goals are joined with `and`: `return show(a) and show(b)`. A proof shows each of them.
    calls = returned.values if isinstance(returned, ast.BoolOp) and isinstance(returned.op, ast.And) else [returned]
    require(all(isinstance(c, ast.Call) for c in calls), "Return the formal goal directly from the theorem.")
    require(len(calls) <= MAX_GOALS, f"State at most {MAX_GOALS} goals.")
    return theorem.name, nodes, local, definitions, assumptions, example, returned, calls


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


def check(program, topic):
    theorem, nodes, local, definitions, assumptions, example, returned, calls = parse(program)
    require(all(isinstance(call.func, ast.Name) and call.func.id in ("show","lasts","happens","joined","reaches")
                for call in calls), "State the goal with show, lasts, happens, joined or reaches.")
    needed = {ref.id for ref in dependencies([*assumptions, *example, *calls], definitions)
              if isinstance(ref, ast.Name) and ref.id in definitions}
    require(needed == definitions.keys(), "Remove unused model definitions.")
    model = Goal(definitions)
    parts = evaluate(model, nodes, local, assumptions, calls, example)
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
    if any(call.func.id == "joined" for call in calls):
        # The empty list is not a mistake: the goal does not know which theorems the proof builds on.
        starter += (f"\n{indent}# The empty list in joined([], ...) is where your theorems go: prove each step in a theorem"
                    f"\n{indent}# above, then name them there, as in joined([step_one, step_two], ...).")
    starter += (f"\n{indent}return {ast.unparse(returned)}\n\n\n@theorem\ndef {theorem}():\n"
                f"    # Goal: {goal}() above, with the same given and the same claim.\n"
                "    return sorry(\"Prove the formal goal.\")\n")
    constructs = {*(call.func.id for call in calls), *model.constructs}
    if assumptions:
        constructs.add("given")
    return {"theorem":theorem,"statement":statement,"starter":starter,"constructs":sorted(constructs)}


def evaluate(model, nodes, local, assumptions, calls, example=(), check_example=True):
    """The statement data of each goal in calls, all under the same assumptions and definitions.

    The example is checked against the assumptions once, on the model as written. The astronomy check
    evaluates a changed model only to compare targets, so it passes check_example=False.
    """
    # Top-level definitions run before the assumptions in a real Totum program.
    for node in nodes:
        model.get(node.targets[0].id)
    given = model.claims(assumptions)
    # Read before the check below: given runs before the theorem's own lines, so its example
    # cannot use a name defined there either.
    named = read_example(model, example)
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
            own = next((kw.value for kw in call.keywords if kw.arg == "example"), None)
            if own is not None:
                require(isinstance(own, (ast.List, ast.Tuple)) and own.elts,
                        f"Give the example of {kind} as a list such as example=[x == 2, y == 1].")
                state = read_example(model, own.elts)
        finally:
            del prover._now.given[before:]
        start, throughout = list(data.get("start", ())), list(data.get("throughout", ()))
        # The search for a case depends on the order of its claims, so search them in totum's order:
        # lasts asks for throughout, then always and never_falls; joined asks for start, then throughout (#86).
        starting = throughout + start if kind == "lasts" else start + throughout
        premises = list(data.get("given", ())) + starting
        if own is not None:
            # A motion's own example names a state at its start, which meets what is given and what the
            # motion starts from and keeps throughout, as totum asks of it.
            require(not check_example or meets(state, [*given, *starting]),
                    f"The example of {kind} does not meet the assumptions, start and throughout.")
            premises = []
        # The example already met the assumptions. What a motion adds at its start is searched for, with
        # the 5000 tries totum gives it, so a goal is not refused here for luck that totum would have.
        require(kind == "reaches" or not premises or (example and not starting)
                or prover._a_case(premises, 5000) is not None,
                "No consistent case was found for the assumptions and starting conditions. If there is one, "
                + (f"name it with {kind}(..., example=[x == 2, ...])." if starting
                   else "name it with given(..., example=[x == 2, ...])."))
        for field in ("given", "always", "start", "throughout", "goal"):
            data[field] = [table.claim(claim) for claim in data.get(field, ())]
        data["atoms"] = table.data()
        parts.append(data)
    return parts


def read_example(model, nodes):
    """The claims of an example. Only there may a number carry its unit, as in quantity("7 m")."""
    if not nodes:
        return []
    model.example = True
    try:
        return model.claims(nodes)
    except ChemError as error:
        raise Invalid(f"Fix the example: {error}.") from None
    finally:
        model.example = False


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


def main():
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    try:
        result = check(job["program"],job["topic"])
    except Invalid as error:
        result = {"error":str(error)}
    except (ChemError, certificates.Refused, SyntaxError, TypeError, ValueError, ArithmeticError, LookupError, AttributeError, RecursionError, MemoryError):
        result = {"error":"Totum could not read the goal. Check the syntax, units and comparisons in the model."}
    result = json.dumps({"lease": job["lease"], **result})
    if sys.argv[2] == "-":
        print(result)
    else:
        Path(sys.argv[2]).write_text(result, encoding="utf-8")


if __name__ == "__main__":
    main()
