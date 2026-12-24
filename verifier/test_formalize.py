import ast
import io
import json
import random
import subprocess
import sys
import tempfile
import tokenize
import unittest
import unittest.mock
from pathlib import Path

from totum import certificates, library

import formalize
from formalize import TELLS, TOPIC_LAWS, LIBRARY, Invalid, accept, check
from goal_statement import render_goal
from batch_judge import check_isolated
from judge import judge_one


def proof_statement(program):
    with tempfile.TemporaryDirectory() as temp:
        source = Path(temp) / "test.totum.py"
        source.write_text(program, encoding="utf-8")
        proofs = source.with_suffix(".json")
        result = subprocess.run([sys.executable,"-m","totum","--no-sorry","--proofs",str(proofs),str(source)],
                                capture_output=True,text=True)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        data = json.loads(proofs.read_text())
        checked = certificates.check(data)
        if checked.problems:
            raise AssertionError(checked.problems)
        return render_goal(checked.theorems[-1][0], data, data["theorems"][-1])


class Formalize(unittest.TestCase):
    def test_given_example_names_a_case_the_search_misses(self):
        # x = 7919, y = 7907 meets both, but totum's search does not find it (it finds small cases such as
        # x = 7, y = 1 since totum 0.8): totum's given takes example= for this, and so does the checker (#80).
        head = 'from totum import *\nx = unknown("x")\ny = unknown("y")\n@theorem\ndef apart():\n'
        without = head + "    with given(x * y == 62615533, x - y == 12):\n        return show(x > y)\n"
        with self.assertRaisesRegex(Invalid, "example="):
            check(without, "physics")
        program = head + ("    with given(x * y == 62615533, x - y == 12, example=[x == 7919, y == 7907]):\n"
                          "        return show(x > y)\n")
        result = check(program, "physics")
        self.assertEqual(result["statement"], proof_statement(program))
        self.assertIn("with given(x * y == 62615533, x - y == 12, example=[x == 7919, y == 7907]):", result["starter"])
        self.assertNotIn("example", result["statement"])

    def test_example_names_numbers_with_their_units(self):
        # An unknown in metres needs a number in metres: quantity("7 m"), as in totum. A bare 7 is
        # refused with what is wrong with the example, not the generic error.
        head = 'from totum import *\nx = unknown("x", "m")\ny = unknown("y", "m")\n@theorem\ndef apart():\n'
        program = head + ('    with given(x > 0, y > 0, x == 7 * y, example=[x == quantity("7 m"), '
                          'y == quantity("1 m")]):\n        return show(x > y)\n')
        result = check(program, "physics")
        self.assertEqual(result["statement"], proof_statement(program))
        self.assertIn('example=[x == quantity("7 m"), y == quantity("1 m")]', result["starter"])
        bare = head + "    with given(x > 0, y > 0, x == 7 * y, example=[x == 7, y == 1]):\n        return show(x > y)\n"
        with self.assertRaisesRegex(Invalid, "Fix the example: .*units"):
            check(bare, "physics")
        in_goal = head + '    with given(x > 0, y > 0):\n        return show(x + quantity("1 m") > y)\n'
        with self.assertRaisesRegex(Invalid, "not in the goal"):
            check(in_goal, "physics")

    def test_given_states_a_sourced_range_in_its_units(self):
        # A measured range belongs in given, so it may carry its unit there. The goal stays
        # unit-free: it compares the unknowns, and the threshold is pinned as one of them.
        head = ('from totum import *\ny = unknown("Y", "Pa")\ncap = unknown("cap", "Pa")\n'
                '@theorem\ndef under():\n')
        program = head + ('    with given(y >= quantity("300000 Pa"), y <= quantity("3000000 Pa"),\n'
                          '               cap >= quantity("6000000 Pa"), cap <= quantity("6000000 Pa")):\n'
                          '        return show(y * exact("2") <= cap)\n')
        result = check(program, "physics")
        # What gets pinned carries the numbers in base units and no unit text of its own.
        self.assertIn("Y - 300000 >= 0", result["statement"])
        self.assertIn("-2 * Y + cap >= 0", result["statement"])
        self.assertNotIn("quantity", result["statement"])
        # A range whose two ends disagree on dimension is refused, with the reason given.
        wrong = head + ('    with given(y >= quantity("300000 Pa"), y <= quantity("3 m")):\n'
                        '        return show(y <= cap)\n')
        with self.assertRaisesRegex(Invalid, "Fix the assumptions: .*units"):
            check(wrong, "physics")

    def test_example_cannot_use_a_name_defined_in_the_theorem(self):
        # given runs before the theorem's own lines, so `one` would not exist yet when the goal runs.
        program = """from totum import *
x = unknown("x")
@theorem
def positive():
    with given(x > 0, example=[x == one]):
        one = 1
        return show(x + one > 0)
"""
        with self.assertRaisesRegex(Invalid, "model variables above the theorem"):
            check(program, "physics")

    def test_astronomy_check_does_not_retest_the_example(self):
        # The astronomy check doubles escape_speed to see that the goal depends on it. That changes the
        # assumption to x == 4, so the example x == 2 must not be checked against the changed model.
        program = """from totum import *
orbits = use("orbits")
x = unknown("x")
@theorem
def escapes():
    with given(x == orbits.escape_speed(2, 1), example=[x == 2]):
        return show(orbits.escape_speed(x, 1) > 1)
"""
        self.assertIn("orbits.escape_speed", check(program, "astronomy")["constructs"])

    def test_a_goal_is_bounded_by_its_size_not_its_syntax_nodes(self):
        # team#91: no cap on syntax nodes (it was 600, then 1,200). The program is capped at 16 KiB, as the
        # API, pol and the site form cap it, and the rendered goal at 24 KiB.
        def program(count):
            names = [f"u{i}" for i in range(count)]
            return "\n".join(["from totum import *", *(f'{v} = unknown("{v}")' for v in names), "@theorem",
                              "def big():", f"    return show({' + '.join(f'{v} * {v}' for v in names)} >= 0)\n"])
        large = program(150)
        self.assertGreater(sum(1 for _ in ast.walk(ast.parse(large))), 2_000)
        self.assertIn("u149**2", check(large, "physics")["statement"])
        too_big = program(700)
        self.assertGreater(len(too_big.encode()), 16 << 10)
        with self.assertRaisesRegex(Invalid, "keep it to 16 KiB"):
            check(too_big, "physics")

    def test_astronomy_check_does_not_read_a_motion_example(self):
        # The astronomy check doubles the gravity force to see that the goal depends on it. The example
        # divides by 2 - force, which is 1 as written and 0 on the doubled model, so reading it there
        # would refuse a goal that is valid as written.
        program = """from totum import *
raw = use("interacting_bodies")
left = raw.body(1, [0], [0])
right = raw.body(1, [1], [0])
pull = raw.gravity(1)
x = unknown("x")
@theorem
def stays():
    return lasts([(x, pull(left, right)[0])], always=[x > 0], example=[x == 1 / (2 - pull(left, right)[0])])
"""
        self.assertIn("interacting_bodies.gravity", check(program, "astronomy")["constructs"])

    def test_a_show_goal_with_a_counterexample_is_refused(self):
        # No answer can prove a claim that is false in a case its assumptions allow, as in the published
        # c-106a3ef7223c: nothing there keeps the final black hole from being smaller than the first two.
        head = 'from totum import *\na = unknown("a")\nb = unknown("b")\nc = unknown("c")\n@theorem\ndef goal():\n'
        area = "show(c**2 >= a**2 + b**2)"
        for given, goal in (("a > 0, b > 0, c > 0, example=[a == 10, b == 10, c == 15]", area),
                            ("a > 0, b > 0, c > 0", "show(a + b > 0) and " + area)):
            with self.subTest(goal=goal), self.assertRaisesRegex(Invalid, "false as stated: .* The case: a = "):
                check(head + f"    with given({given}):\n        return {goal}\n", "physics")
        # With the assumption that was missing, the goal is true, and what is published is what totum proves.
        program = head + "    with given(a > 0, b > 0, c >= a + b):\n        return " + area + "\n"
        self.assertEqual(check(program, "physics")["statement"], proof_statement(program))

    def test_a_counterexample_is_searched_for_near_the_example(self):
        # Two equalities hold kappa_p and kappa_ec, as in the published c-ab98ee599994. Numbers drawn one by one do
        # not meet both, so totum's search finds nothing. The example meets them, and a step away the claim fails.
        head = "from totum import *\n" + "".join(f'{name} = unknown("{name}")\n' for name in
                                                 ("p", "e", "s", "w", "low", "high", "z", "d"))
        head += """@theorem
def agree():
    with given(s > 0, w < 0, s**2 == -w, high > low, low > 0, (high - low) * p == s, z > 0, d > 0, e * z * d == s%s,
               example=[w == exact("-0.16"), s == exact("0.4"), low == 3, high == 4, p == exact("0.4"), z == 4,
                        d == exact("0.25"), e == exact("0.4")]):
        return show(abs(p - e) <= exact("0.07"))
"""
        with self.assertRaisesRegex(Invalid, "false as stated: .* The case: .*p = "):
            check(head % "", "physics")
        # Tied to each other, the two agree, so no case is found and the goal is taken.
        self.assertIn("goal", check(head % ", high - low == z * d", "physics")["statement"])
        # A number that no assumption is about, and the example leaves out, as in the published c-c39c2ab35dd9.
        free = """from totum import *
t = unknown("t")
part = unknown("part")
@theorem
def seen():
    with given(t == 5, example=[t == 5]):
        return show(t > 4) and show(abs(100 * part - 17) <= 2)
"""
        with self.assertRaisesRegex(Invalid, "false as stated: .* The case: .*part = "):
            check(free, "physics")

    def test_happens_example_comes_before_the_goal(self):
        # totum adds the goal's opposite before it checks a happens example: x == 10 already meets x >= 10.
        head = 'from totum import *\nx = unknown("x")\n@theorem\ndef arrives():\n    return '
        goal = "happens(x >= 10, [(x, 1)], counts_down=10 - x, by=1, example=[{}])\n"
        with self.assertRaisesRegex(Invalid, "the goal is already met there"):
            check(head + goal.format("x == 10"), "physics")
        program = head + goal.format("x == 0")
        self.assertEqual(check(program, "physics")["statement"], proof_statement(program))

    def test_happens_example_is_a_state_its_proof_has_to_pass(self):
        # At every state where the goal is not met, totum's happens shows that counts_down is at least zero
        # and falls at a rate of at least by. The example is such a state, so a goal where either fails
        # there is false as stated, as the published goal of #97 was.
        head = 'from totum import *\nx = unknown("x")\nv = unknown("v")\n@theorem\ndef arrives():\n    return '
        rates = "[(x, v), (v, 0 * v)]"
        for goal in (f"happens(x > 10, {rates}, counts_down=10 - x, by=1, example=[x == 0, v == 0])",
                     f"happens(x > 10, {rates}, counts_down=5 - x, by=1, throughout=[v >= 1], example=[x == 6, v == 1])"):
            with self.subTest(goal=goal), self.assertRaisesRegex(Invalid, "fall at a rate of at least by"):
                check(head + goal + "\n", "physics")
        program = head + f"happens(x > 10, {rates}, counts_down=10 - x, by=1, throughout=[v >= 1], example=[x == 0, v == 1])\n"
        self.assertEqual(check(program, "physics")["statement"], proof_statement(program))
        # An example that gives no number for what only counts_down mentions doesn't settle it, and totum proves this.
        program = head + "happens(x > 10, [(x, 1)], counts_down=11 - x + v * v, by=1, example=[x == 0])\n"
        self.assertEqual(check(program, "physics")["statement"], proof_statement(program))
        # But it falls at the rate 1 whatever v is, so by=2 fails without a number for v too.
        with self.assertRaisesRegex(Invalid, "fall at a rate of at least by"):
            check(program.replace("by=1", "by=2"), "physics")

    def test_happens_partial_example_refuses_a_countdown_that_is_always_negative(self):
        head = 'from totum import *\nx = unknown("x")\nv = unknown("v")\n@theorem\ndef arrives():\n    return '
        goal = "happens(x > 10, [(x, 1)], counts_down=5 - x - v * v, by=1, example=[x == 6])"
        with self.assertRaisesRegex(Invalid, "fall at a rate of at least by"):
            check(head + goal + "\n", "physics")

        # At x == 4 the countdown can be positive or negative, depending on v.
        check(head + goal.replace("x == 6", "x == 4") + "\n", "physics")

    def test_motion_example_names_a_starting_state(self):
        # The hard conditions are in throughout, not in given, as in the three-body goal of #80. totum's
        # happens and lasts take their own example= for that, and so does the checker.
        head = 'from totum import *\nx = unknown("x")\ny = unknown("y")\nz = unknown("z")\n@theorem\ndef goal():\n    return '
        hard = "throughout=[y * z == 62615533, y - z == 12]"
        arrive = f"happens(x >= 10, [(x, 1), (y, 0), (z, 0)], counts_down=10 - x, by=1, {hard}"
        with self.assertRaisesRegex(Invalid, r"happens\(\.\.\., example="):
            check(head + arrive + ")\n", "physics")
        for goal in (arrive + ", example=[x == 0, y == 7919, z == 7907])",
                     f"lasts([(x, 1), (y, 0), (z, 0)], always=[x > 0], {hard}, example=[x == 1, y == 7919, z == 7907])"):
            with self.subTest(goal=goal[:5]):
                program = head + goal + "\n"
                result = check(program, "physics")
                self.assertEqual(result["statement"], proof_statement(program))
                self.assertIn("example=[x ==", result["starter"])
        for example, message in (("[x == 0, y == 1, z == 1]", "does not meet the assumptions, start and throughout"),
                                 ("[]", "as a list"), ("[x == 0, y == 7]", "no number for z")):
            with self.subTest(example=example), self.assertRaisesRegex(Invalid, message):
                check(head + arrive + f", example={example})\n", "physics")

    def test_refuses_an_example_that_does_not_fit(self):
        head = 'from totum import *\nx = unknown("x")\ny = unknown("y")\n@theorem\ndef apart():\n'
        for given, message in (
            ("example=[x == 1, y == 1]", "does not meet"),
            ("example=[x == 7]", "no number for y"),
            ("example=[x > 7, y == 1]", "one number at a time"),
            ("example=[]", "as a list"),
            ("examples=[x == 7, y == 1]", "only assumptions and example"),
        ):
            program = head + f"    with given(x * y == 7, x - y == 6, {given}):\n        return show(x > y)\n"
            with self.subTest(given=given), self.assertRaisesRegex(Invalid, message):
                check(program, "physics")

    def test_open_goal_and_proof_have_the_same_statement(self):
        program = """from totum import *
x = unknown("x", "m")
y = unknown("y", "m")
@theorem
def positive():
    with given(y > 0, x > y):
        return show(x + y > 0)
"""
        out = check(program,"physics")
        self.assertEqual(out["statement"],proof_statement(program))
        self.assertIn("return sorry(",out["starter"])
        self.assertEqual(out["constructs"],["given","show","unknown"])

    def test_motion_goal(self):
        program = """from totum import *
x = unknown("x", "m")
v = unknown("v", "m/s")
@theorem
def keep_moving():
    return lasts([(x, v), (v, 0)], always=[], never_falls=[v >= 0, x >= 0])
"""
        result = check(program,"physics")
        self.assertIn("x changes at the rate v",result["statement"])
        self.assertEqual(result["statement"],proof_statement(program))

    def test_lasts_without_always_is_refused(self):
        # totum's lasts requires always, so this goal would pass here and fail in the prover (#80).
        program = """from totum import *
x = unknown("x", "m")
v = unknown("v", "m/s")
@theorem
def stays_nonneg():
    return lasts([(x, v), (v, 0)], never_falls=[v >= 0, x >= 0])
"""
        with self.assertRaisesRegex(Invalid, "always=\\[\\]"):
            check(program, "physics")

    def test_arrival_and_eventual_goals_match_their_proofs(self):
        for goal in (
            "reaches([(x, 1)], start=[x == 0], goal=[x == 1], within=2)",
            "happens(x >= 1, [(x, 1)], counts_down=1 - x, by=1)",
        ):
            with self.subTest(goal=goal):
                program = 'from totum import *\nx = unknown("x")\n@theorem\ndef reaches_one():\n    return ' + goal + '\n'
                self.assertEqual(check(program, "physics")["statement"], proof_statement(program))

    def test_astronomy_requires_a_model(self):
        program = """from totum import *
x = unknown("x")
@theorem
def weak():
    return show(x**2 >= 0)
"""
        with self.assertRaisesRegex(Invalid,"gravity model"):
            check(program,"astronomy")

    def test_gravity_from_totum_defines_the_rates(self):
        program = """from totum import *
raw = use("interacting_bodies")
g = unknown("G", "m^3 kg^-1 s^-2")
m = unknown("M", "kg")
n = unknown("N", "kg")
x = unknown("x", "m")
v = unknown("v", "m/s")
planet = raw.body(m, [0], [0])
probe = raw.body(n, [x], [v])
pull = raw.gravity(g)
@theorem
def escapes():
    with given(g > 0, m > 0, n > 0, x > 0):
        force = pull(probe, planet)
        rates = [(x, v), (v, force[0] / n)]
        return lasts(rates, always=[x > 0, v > 0])
"""
        result = check(program,"astronomy")
        self.assertIn("interacting_bodies.gravity",result["constructs"])
        self.assertIn("v changes at the rate",result["statement"])

    def test_decorative_orbit_formula_does_not_define_a_goal(self):
        program = """from totum import *
orbits = use("orbits")
pull = unknown("G M", "m^3 s^-2")
radius = unknown("R", "m")
speed = unknown("v", "m/s")
@theorem
def anything():
    with given(pull > 0, radius > 0, speed > 0):
        escape = orbits.escape_speed(pull, radius)
        return show(speed + escape - escape > 0)
"""
        with self.assertRaisesRegex(Invalid, "gravity model"):
            check(program, "astronomy")

    def test_spacetime_can_define_an_analytical_goal(self):
        program = """from totum import *
spacetime = use("spacetime")
t = unknown("t", "s")
x = unknown("x", "m")
@theorem
def signals_can_cross():
    with given(t > 0):
        return show(spacetime.interval([t, x]) > 0)
"""
        result = check(program, "astronomy")
        self.assertIn("spacetime.interval", result["constructs"])
        self.assertIn("t", result["statement"])
        self.assertIn("x", result["statement"])

    def test_reaches_keeps_conditions_on_moving_quantities_in_the_start(self):
        program = """from totum import *
x = unknown("x")
@theorem
def arrival():
    with given(x < 0):
        return reaches([(x, 1)], start=[x == 0], goal=[x == 1], within=2)
"""
        with self.assertRaisesRegex(Invalid, "moving quantities in the starting box"):
            check(program, "physics")

    def test_two_body_acceleration_uses_gravity_in_the_certificate_goal(self):
        program = """from totum import *
raw = use("interacting_bodies")
g = unknown("G", "m^3 kg^-1 s^-2")
m = unknown("M", "kg")
n = unknown("N", "kg")
x = unknown("x", "m")
y = unknown("y", "m")
v = unknown("v", "m/s")
w = unknown("w", "m/s")
left = raw.body(m, [x], [v])
right = raw.body(n, [y], [w])
pull = raw.gravity(g)
@theorem
def two_bodies_pull_together():
    with given(g > 0, m > 0, n > 0, x < y):
        force = pull(left, right)
        rates = [(x, v), (y, w), (v, force[0] / m), (w, -force[0] / n)]
        return show(change(v - w, rates) > 0)
"""
        result = check(program, "astronomy")
        self.assertIn("interacting_bodies.gravity", result["constructs"])
        self.assertEqual(result["statement"], proof_statement(program))

    def test_judges_accept_only_the_pinned_open_goal(self):
        program = """from totum import *
x = unknown("x", "m")
y = unknown("y", "m")
@theorem
def positive():
    with given(y > 0, x > 0):
        return show(x + y > 0)
"""
        goal = check(program, "physics")
        meta = {"topic": "physics", "theorem": goal["theorem"]}

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            problem, answer = root / "problems" / "motion", root / "answers" / "motion"
            problem.mkdir(parents=True)
            answer.mkdir(parents=True)
            (problem / "statement.txt").write_text(goal["statement"])
            (problem / "problem.json").write_text(json.dumps(meta))
            starter = problem / "problem.totum.py"
            starter.write_text(goal["starter"])
            (answer / "exit.txt").write_text("0")
            proofs = answer / "proofs.json"
            source = root / "answer.totum.py"
            for code, verdict in ((program, "proved"), (program.replace("x + y", "y"), "failed")):
                source.write_text(code)
                subprocess.run([sys.executable, "-m", "totum", "--no-sorry", "--proofs", str(proofs),
                                str(source)], check=True, capture_output=True)
                self.assertEqual(judge_one("motion", problem.parent, answer.parent)["verdict"], verdict)
                report = check_isolated(proofs, "positive", open_goal=True)
                self.assertEqual(report["found"][0]["text"] == goal["statement"], verdict == "proved")

    def test_several_goals_match_their_proof_in_any_order(self):
        program = """from totum import *
x = unknown("x", "m")
y = unknown("y", "m")
@theorem
def both_hold():
    with given(y > 0, x > y):
        return show(x + y > 0) and show(x * y > 0)
"""
        out = check(program, "physics")
        swapped = program.replace("show(x + y > 0) and show(x * y > 0)", "show(x * y > 0) and show(x + y > 0)")
        self.assertEqual(out["statement"], proof_statement(program))
        self.assertEqual(out["statement"], proof_statement(swapped))
        self.assertEqual(out["statement"], check(swapped, "physics")["statement"])
        self.assertEqual(out["statement"].count("# Totum open goal v1"), 2)
        self.assertIn("return show(x + y > 0) and show(x * y > 0)", out["starter"])
        # Goals of different kinds can be stated together.
        mixed = """from totum import *
x = unknown("x")
@theorem
def one_and_rising():
    return show(x * x >= 0) and reaches([(x, 1)], start=[x == 0], goal=[x == 1], within=2)
"""
        result = check(mixed, "physics")
        self.assertEqual(result["statement"], proof_statement(mixed))
        self.assertTrue({"show", "reaches"} <= set(result["constructs"]))

    def test_the_starter_says_when_a_law_states_more_than_the_goal(self):
        # Newton's kinetic energy is for slow bodies. At each call with an unknown speed totum states that the speed
        # is in that range, beside the goal, so the goal's own body does not prove the goal. The formula does.
        program = """from totum import *
mechanics = use("mechanics")
m = unknown("m", "kg")
v = unknown("v", "m/s")
@theorem
def moving():
    with given(m > 0, v > 0, v < quantity("29979245 m/s"), example=[m == quantity("1 kg"), v == quantity("1 m/s")]):
        return show(mechanics.kinetic_energy(m, v) > 0)
"""
        goal = check(program, "physics")
        self.assertIn("        # In the theorem, write out the formula of mechanics.kinetic_energy instead of calling it.",
                      goal["starter"])
        self.assertIn("        # Then take away its use(...) if nothing else calls it:", goal["starter"])
        self.assertNotEqual(goal["statement"], proof_statement(program))
        written_out = program.replace("mechanics.kinetic_energy(m, v)", "m * v ** 2 / 2")
        self.assertEqual(goal["statement"], proof_statement(written_out))
        # The import is not part of what is stated, so the proof is the same without it.
        no_import = written_out.replace('mechanics = use("mechanics")\n', "")
        self.assertNotIn("use(", no_import)
        self.assertEqual(goal["statement"], proof_statement(no_import))
        # Near the size limit the shorter note stays, and only then does the goal go without one.
        size = len(goal["starter"].encode())
        with unittest.mock.patch.object(formalize, "MAX_STARTER_BYTES", size - 1):
            shorter = check(program, "physics")["starter"]
        self.assertIn("write out the formula of mechanics.kinetic_energy", shorter)
        self.assertNotIn("take away its use(...)", shorter)
        with unittest.mock.patch.object(formalize, "MAX_STARTER_BYTES", len(shorter.encode()) - 1):
            self.assertNotIn("write out the formula", check(program, "physics")["starter"])
        deeply_indented = program.replace("        return", " " * 11_000 + "return")
        starter = check(deeply_indented, "physics")["starter"]
        self.assertIn("write out the formula of mechanics.kinetic_energy", starter)
        self.assertIn(" " * 11_000 + "return show", starter)
        with_instance = program.replace(
            "@theorem\n", '@theorem(example=[m == quantity("1 kg"), v == quantity("1 m/s")])\n',
        )
        accepted = accept(with_instance, "physics")
        self.assertEqual(accepted["statement"], goal["statement"])
        self.assertIn("write out the formula of mechanics.kinetic_energy", accepted["starter"])
        self.assertIn("def moving_goal():", accepted["starter"])
        self.assertNotIn("with stated(", accepted["starter"])
        # A law without a range states nothing more.
        for call in ("mechanics.momentum(m, v) > 0", "mechanics.work(m, v) > 0"):
            other = program.replace("mechanics.kinetic_energy(m, v) > 0", call)
            with self.subTest(call=call):
                goal = check(other, "physics")
                self.assertNotIn("write out the formula", goal["starter"])
                self.assertEqual(goal["statement"], proof_statement(other))

    def test_a_law_called_above_the_theorem_does_not_add_a_note(self):
        # A range checked at module level is outside the theorem.
        above = """from totum import *
heat_flow = use("heat_flow")
a = unknown("a")
b = unknown("b")
z = unknown("z")
wall = heat_flow.resistance(a**2 + 1, b**2 + 1)
@theorem
def goal():
    with given(z > 0):
        return show(z + wall - wall > 0)
"""
        goal = check(above, "physics")
        self.assertNotIn("write out the formula", goal["starter"])
        self.assertEqual(goal["statement"], proof_statement(above))

    def test_one_goal_renders_as_before(self):
        # A single goal is rendered exactly as it was before several goals were allowed, so pinned problems stay.
        from goal_statement import canonical_goal
        from formalize import Goal, evaluate, parse
        program = """from totum import *
x = unknown("x", "m")
@theorem
def positive():
    with given(x > 0):
        return show(x + x > 0)
"""
        theorem, nodes, local, definitions, assumptions, _, _, _, calls = parse(program)
        [data] = evaluate(Goal(definitions), nodes, local, assumptions, calls)
        self.assertEqual(check(program, "physics")["statement"], canonical_goal(theorem, data))

    def test_refuses_repeated_too_many_or_or_joined_goals(self):
        head = 'from totum import *\nx = unknown("x")\n@theorem\ndef goals():\n    with given(x > 0):\n        return '
        for body in ("show(x > 0) and show(x > 0)", "show(x > 0) or show(x + 1 > 0)",
                     " and ".join(f"show(x + {n} > 0)" for n in range(9))):
            with self.subTest(body=body[:40]), self.assertRaises(Invalid):
                check(head + body + "\n", "physics")

    def test_judges_need_every_goal(self):
        program = """from totum import *
x = unknown("x", "m")
y = unknown("y", "m")
@theorem
def both_hold():
    with given(y > 0, x > 0):
        return show(x + y > 0) and show(x * y > 0)
"""
        goal = check(program, "physics")
        meta = {"topic": "physics", "theorem": goal["theorem"]}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            problem, answer = root / "problems" / "pair", root / "answers" / "pair"
            problem.mkdir(parents=True)
            answer.mkdir(parents=True)
            (problem / "statement.txt").write_text(goal["statement"])
            (problem / "problem.json").write_text(json.dumps(meta))
            starter = problem / "problem.totum.py"
            starter.write_text(goal["starter"])
            (answer / "exit.txt").write_text("0")
            proofs, source = answer / "proofs.json", root / "answer.totum.py"
            both = "show(x + y > 0) and show(x * y > 0)"
            for code, verdict in ((program, "proved"),
                                  (program.replace(both, "show(x * y > 0) and show(x + y > 0)"), "proved"),
                                  (program.replace(both, "show(x + y > 0)"), "failed"),
                                  (program.replace(both, both + " and show(x + 2 * y > 0)"), "failed")):
                with self.subTest(code=code.splitlines()[-1].strip()):
                    source.write_text(code)
                    subprocess.run([sys.executable, "-m", "totum", "--no-sorry", "--proofs", str(proofs), str(source)],
                                   check=True, capture_output=True)
                    self.assertEqual(judge_one("pair", problem.parent, answer.parent)["verdict"], verdict)
                    report = check_isolated(proofs, "both_hold", open_goal=True)
                    self.assertEqual(report["found"][0]["text"] == goal["statement"], verdict == "proved")

    def test_says_what_a_law_takes_when_the_arguments_do_not_fit(self):
        # Python's own TypeError reached the author as "could not read the goal", with no word on which call or why.
        head = ('from totum import *\nmechanics = use("mechanics")\nm = unknown("m")\nv = unknown("v")\n'
                "@theorem\ndef moving():\n    with given(m > 0, v > 0):\n        return show(mechanics.")
        for call, count in (("momentum(m)", 1), ("momentum(m, v, v)", 3), ("momentum()", 0)):
            with self.subTest(call=call), self.assertRaisesRegex(
                    Invalid, rf"mechanics\.momentum takes mass, speed, in that order\. It was given {count}\."):
                check(head + call + " > 0)\n", "physics")
        self.assertIn("mechanics.momentum", check(head + "momentum(m, v) > 0)\n", "physics")["constructs"])

    def test_every_enabled_function_renders_a_goal(self):
        # Each enabled function, called with positive unknowns, must give a goal the renderer can state exactly.
        # These were enabled before this test and need inputs of a given shape: units (kinetic_energy,
        # flow_energy, the qubit pulses), vectors (spacetime.interval, force_on_charge), a valid range
        # (floating_share, orbit_speed), an order between exact inputs (isotope_ceiling compares the two
        # wavenumbers to know which is light), or they carry a decimal constant (Coulomb's, mu_0, 2 pi) and so
        # cannot state any goal yet. interacting_bodies builds bodies and has its own tests above.
        needs_inputs = {"mechanics.kinetic_energy", "fluids.flow_energy", "fluids.floating_share",
                        "orbits.orbit_speed", "orbits.orbit_period", "spacetime.interval",
                        "magnetism.force_on_charge", "magnetism.field_of_wire", "magnetism.field_in_coil",
                        "electrostatics.force", "electrostatics.potential_energy",
                        "physical_qubits.turning_rate", "physical_qubits.pulse_time", "barriers.isotope_ceiling",
                        "kinetics.rate", "fine_structure.lande_factor"}  # Tested separately below.
        import annotationlib
        import inspect
        for program, names in sorted(LIBRARY.items()):
            if program == "interacting_bodies":
                continue
            # The part that a goal runs. Whole, the programs take ten minutes to load.
            parts = formalize.cut_programs(((program, tuple(sorted(names - {"two_body_period"}))),))
            module = parts[library._resolve_use(program, None)].public
            for name in sorted(names):
                if f"{program}.{name}" in needs_inputs | {"orbits.two_body_period"}:
                    continue
                signature = inspect.signature(getattr(module, name), annotation_format=annotationlib.Format.STRING)
                if any(p.kind == p.VAR_POSITIONAL for p in signature.parameters.values()):
                    continue
                args = [f"a{i}" for i, p in enumerate(signature.parameters.values()) if p.default is inspect._empty]
                program_text = "\n".join([
                    "from totum import *", f'lib = use("{program}")', *(f'{a} = unknown("{a}")' for a in args),
                    "@theorem", "def goal():", f"    with given({', '.join(f'{a} > 0' for a in args)}):",
                    f"        value = lib.{name}({', '.join(args)})", "        return show(value * value >= 0)", ""])
                with self.subTest(function=f"{program}.{name}"):
                    self.assertIn(f"{program}.{name}", check(program_text, "physics")["constructs"])

    def test_a_rate_law_renders_with_its_orders(self):
        # kinetics.rate takes the concentrations and their orders as lists, and gives the rate law's formula.
        program = ('from totum import *\nlaw = use("kinetics")\nk = unknown("k")\na = unknown("a")\n'
                   '@theorem(example=[k == 2, a == 3])\ndef rate_is_positive():\n    with given(k > 0, a > 0):\n'
                   '        return show(law.rate(k, [a], [2]) > 0)\n')
        result = accept(program, "chemistry")
        self.assertIn("kinetics.rate", result["library"])
        self.assertEqual(result["statement"], proof_statement(program))

    def test_lande_factor_takes_exact_angular_momentum(self):
        program = """from totum import *
fine = use("fine_structure")
b = unknown("b")
@theorem(example=[b == 2])
def splitting():
    with given(b > 0):
        return show(fine.lande_factor(1, exact("0.5"), exact("1.5")) * b > b)
"""
        result = accept(program, "quantum")
        self.assertIn("fine_structure.lande_factor", result["library"])
        self.assertIn("so: (1/3) * b > 0", result["statement"])
        with self.assertRaisesRegex(Invalid, "lande_factor exact angular momentum numbers"):
            check(program.replace('lande_factor(1,', 'lande_factor(b,'), "quantum")

    def test_astronomy_goal_can_use_curved_spacetime(self):
        program = """from totum import *
curved = use("curved_spacetime")
GM = unknown("GM", "m^3 s^-2")
r = unknown("r", "m")
@theorem
def horizon_is_inside():
    with given(GM > 0, r > 0):
        horizon = curved.schwarzschild_radius(GM)
        return show(r - horizon < r)
"""
        result = check(program, "astronomy")
        self.assertIn("curved_spacetime.schwarzschild_radius", result["constructs"])
        self.assertIn("GM", result["statement"])

    def test_refuses_prose_and_does_not_execute_calls(self):
        for body in ('return sorry("trust me")','return show(True)','return show(__import__("os"))'):
            with self.subTest(body=body), self.assertRaises(Invalid):
                check("from totum import *\n@theorem\ndef claim():\n    "+body+"\n","physics")


def theorem(name, body, given=""):
    """One @theorem of a test program: `body` is what it returns, `given` the conditions of its with block."""
    if given:
        return f"@theorem\ndef {name}():\n    with given({given}):\n        return {body}\n"
    return f"@theorem\ndef {name}():\n    return {body}\n"


class FormalizeJoined(unittest.TestCase):
    """joined([], rates, start=, always=, throughout=): where a motion starts, and what holds from then on."""

    UNKNOWNS = 'from totum import *\ny = unknown("y")\nu = unknown("u")\n'

    def both(self, head, lemma, rest, given=""):
        """The open goal and a proof: the same joined, over [] and over a lemma that shows what it builds on."""
        goal = lambda theorems: theorem("goal", f"joined({theorems}, {rest})", given)
        opened = head + "\n" + goal("[]")
        proved = head + "\n" + theorem("lemma", lemma, given) + "\n" + goal("[lemma]")
        return opened, proved

    def assertRoundTrip(self, head, lemma, rest, given=""):
        opened, proved = self.both(head, lemma, rest, given)
        result = check(opened, "physics")
        self.assertEqual(result["statement"], proof_statement(proved))
        self.assertEqual(result["constructs"], sorted({"joined", "unknown", *(["given"] if given else [])}))
        return result["statement"]

    def test_start_and_conclusion_match_a_proof(self):
        text = self.assertRoundTrip(self.UNKNOWNS, "lasts([(y, 1), (u, 1)], always=[], never_falls=[u - y >= 0])",
                                    "[(y, 1), (u, 1)], start=[y == 0, u == 0], always=[u - y >= 0]")
        self.assertEqual(text, "goal\n  u changes at the rate 1\n  y changes at the rate 1\n"
                               "  at first: y == 0 and u == 0\n  so, from then on: u - y >= 0\n  # Totum open goal v1")
        # The order in which the unknowns are declared does not change the text.
        swapped = 'from totum import *\nu = unknown("u")\ny = unknown("y")\n'
        self.assertEqual(self.assertRoundTrip(swapped, "lasts([(y, 1), (u, 1)], always=[], never_falls=[u - y >= 0])",
                                              "[(y, 1), (u, 1)], start=[y == 0, u == 0], always=[u - y >= 0]"), text)

    def test_a_lemma_with_strict_claims_in_always_matches_too(self):
        self.assertRoundTrip(self.UNKNOWNS, "lasts([(y, 1), (u, 1)], always=[y > 0], never_falls=[u - y >= 0])",
                             "[(y, 1), (u, 1)], start=[y > 0, u - y >= 0], always=[y > 0, u - y >= 0]")

    def test_a_constant_that_never_changes_is_said_so(self):
        head = 'from totum import *\ny = unknown("y")\nc = unknown("c")\n'
        text = self.assertRoundTrip(head, "lasts([(y, 1)], always=[], never_falls=[y - c >= 0])",
                                    "[(y, 1)], start=[y - c >= 0], always=[y - c >= 0]")
        self.assertIn("c never changes", text)
        # A constant in the conclusion only, which a lemma about it follows.
        only = self.assertRoundTrip(head, "lasts([(y, 1)], always=[], never_falls=[y >= 0, c**2 >= 0])",
                                    "[(y, 1)], start=[y >= 0, c**2 >= 0], always=[y + c**2 >= 0]")
        self.assertIn("c never changes", only)

    def test_throughout_a_free_quantity_and_given_about_a_constant(self):
        head = 'from totum import *\ny = unknown("y")\nw = unknown("w")\nk = unknown("k")\n'
        text = self.assertRoundTrip(head, "lasts([(y, k)], always=[], never_falls=[y >= 0], throughout=[w > 0])",
                                    "[(y, k)], start=[y == 0], throughout=[w > 0], always=[y >= 0]", given="k > 0")
        # k has something given about it, so it never changes. w has no rate and is only in throughout:
        # at each moment it is some number above 0, and totum does not say it stays one number.
        self.assertIn("k never changes", text)
        self.assertNotIn("w never", text)
        self.assertIn("at every moment: w > 0", text)

    def test_example_is_kept_in_the_starter_and_not_in_the_goal(self):
        head = 'from totum import *\nx = unknown("x")\ny = unknown("y")\nz = unknown("z")\nw = unknown("w")\n'
        hard = "throughout=[y * z == 7, y - z == 6, y * w == 5]"
        goal = f"joined([], [(x, 1), (y, 0), (z, 0), (w, 0)], start=[x == 0], {hard}, always=[x >= 0]"
        with self.assertRaisesRegex(Invalid, r"joined\(\.\.\., example="):
            check(head + theorem("goal", goal + ")"), "physics")
        program = head + theorem("goal", goal + ", example=[x == 0, y == 7, z == 1, w == 5 / 7])")
        result = check(program, "physics")
        self.assertNotIn("example", result["statement"])
        self.assertIn("example=[x == 0, y == 7, z == 1, w == 5 / 7]", result["starter"])
        self.assertIn("at first: x == 0", result["statement"])
        self.assertIn("at every moment: ", result["statement"])
        # The example has to meet start and throughout.
        wrong = goal + ", example=[x == 1, y == 7, z == 1, w == 5 / 7])"
        with self.assertRaisesRegex(Invalid, "does not meet the assumptions, start and throughout"):
            check(head + theorem("goal", wrong), "physics")

    def test_a_theorem_name_may_have_80_characters(self):
        # Some theorem names in the three-body repository are longer than 40 characters, and a goal's
        # name has to match its repository's (#88). A variable's name stays at 40.
        goal = "joined([], [(y, 1), (u, 1)], start=[y == 0], always=[y >= 0])"
        name = "the_pull_of_three_bodies_keeps_the_energy_below"  # 47 characters
        self.assertTrue(check(self.UNKNOWNS + theorem(name, goal), "physics")["statement"].startswith(name + "\n"))
        self.assertTrue(check(self.UNKNOWNS + theorem("t" * 80, goal), "physics")["statement"].startswith("t" * 80 + "\n"))
        with self.assertRaisesRegex(Invalid, "plain @theorem"):
            check(self.UNKNOWNS + theorem("t" * 81, goal), "physics")

    def test_a_contradictory_start_is_refused(self):
        program = self.UNKNOWNS + theorem("goal", "joined([], [(y, 1), (u, 1)], start=[y == 0, y == 1], always=[u >= 0])")
        with self.assertRaisesRegex(Invalid, "No consistent case"):
            check(program, "physics")
        # always is the conclusion: it is not counted as assumed, so a conclusion that the start rules out is fine.
        fine = self.UNKNOWNS + theorem("goal", "joined([], [(y, 1), (u, 1)], start=[y == 0], always=[y > 5])")
        self.assertIn("so, from then on: y - 5 > 0", check(fine, "physics")["statement"])

    def test_lasts_searches_for_a_case_in_totums_order(self):
        # The search for a case depends on the order of its claims. totum's lasts searches throughout
        # first, and refuses this goal; the checker has to refuse it too, or the published goal can't
        # be run by any solver (#86). With an example, both accept it.
        head = 'from totum import *\nx = unknown("x")\ny = unknown("y")\nz = unknown("z")\n'
        goal = "lasts([(x, 1), (y, 0), (z, 0)], always=[x > 0], throughout=[y * z == 7, y - z == 6]"
        with self.assertRaisesRegex(Invalid, "No consistent case"):
            check(head + theorem("goal", goal + ")"), "physics")
        program = head + theorem("goal", goal + ", example=[x == 1, y == 7, z == 1])")
        self.assertEqual(check(program, "physics")["statement"], proof_statement(program))

    def test_a_proof_with_another_statement_does_not_match(self):
        rates = "[(y, 1), (u, 1)]"
        lemma = "lasts([(y, 1), (u, 1)], always=[], never_falls=[u - y >= 0, u + y >= 0])"
        wanted = check(self.both(self.UNKNOWNS, lemma, f"{rates}, start=[y == 0, u == 0], always=[u - y >= 0]")[0], "physics")["statement"]
        for rest in (
            f"{rates}, start=[y == 0, u == 0, y == u], always=[u - y >= 0]",  # a start that says more
            f"{rates}, start=[y == 0, u == 0], always=[u - y >= 0, u + y >= 0]",  # more is shown
            f"{rates}, start=[y == 0, u == 0], always=[u - y >= 0], throughout=[y >= 0]",  # an assumption at every moment
            f"{rates}, start=[y == 0, u - y == 0], always=[u - y >= 0]",  # another start
        ):
            with self.subTest(rest=rest):
                self.assertNotEqual(proof_statement(self.both(self.UNKNOWNS, lemma, rest)[1]), wanted)
        # A weaker start: a proof that assumes less says more, and is another statement.
        weaker = proof_statement(self.both(self.UNKNOWNS, "lasts([(y, 1), (u, 1)], always=[], never_falls=[u - y >= 0])",
                                           f"{rates}, start=[u - y >= 0], always=[u - y >= 0]")[1])
        self.assertNotEqual(weaker, wanted)

    def test_a_proof_that_waited_does_not_match_a_plain_goal(self):
        head = 'from totum import *\nx = unknown("x")\n'
        keeps = theorem("keeps", "lasts([(x, 1)], always=[], never_falls=[x >= 0])")
        arrive = theorem("arrive", "happens(x >= 1, [(x, 1)], counts_down=1 - x, by=1)")
        waited = head + keeps + arrive + theorem("goal", "joined([keeps, arrive], [(x, 1)], start=[x == 0], always=[x >= 0])")
        plain = head + theorem("goal", "joined([], [(x, 1)], start=[x == 0], always=[x >= 0])")
        # It also shows that the goal of happens comes, at a later moment. The plain goal does not say that, so
        # no text is made of the proof, and it is no proof of the goal.
        self.assertIsNone(proof_statement(waited))
        self.assertIn("so, from then on: x >= 0", check(plain, "physics")["statement"])

    def test_a_proof_with_once_does_not_match_a_plain_goal(self):
        head = 'from totum import *\ny = unknown("y")\n'
        lemma = theorem("lemma", "lasts([(y, 1)], always=[], never_falls=[y >= 0])")
        once = head + lemma + theorem("goal", "joined([lemma], [(y, 1)], start=[y >= 0], always=[y >= 0], once=[y >= 0])")
        self.assertIsNone(proof_statement(once))

    def test_a_condition_on_a_moving_quantity_in_given_is_refused(self):
        # It used to be dropped from the printed goal without a word.
        head = 'from totum import *\nx = unknown("x")\nv = unknown("v")\n'
        rates = "[(x, v), (v, 0)]"
        for body in (f"lasts({rates}, always=[v > 0], never_falls=[v >= 0])",
                     f"happens(x >= 10, {rates}, counts_down=10 - x, by=1)"):
            with self.subTest(body=body[:7]), self.assertRaisesRegex(
                    Invalid, r"condition x == 0, which is about a moving quantity.*start of joined.*in throughout"):
                check(head + theorem("goal", body, "x == 0"), "physics")
        # The same claim, with the start where it belongs. The conditions are printed.
        said = check(head + theorem("goal", f"joined([], {rates}, start=[x == 0], always=[v > 0], throughout=[v >= 0])"),
                      "physics")["statement"]
        self.assertIn("at first: x == 0", said)
        self.assertIn("at every moment: v >= 0", said)
        # A condition on something that does not move is still an assumption.
        kept = check(head + 'k = unknown("k")\n' + theorem("goal", f"lasts({rates}, always=[v > 0])", "k > 5"), "physics")
        self.assertIn("given: k - 5 > 0", kept["statement"])
        # A condition that the goal says in its own words is kept: totum only uses it to define the rates.
        said = check(head + theorem("goal", f"lasts({rates}, always=[v > 0])", "v > 0"), "physics")
        self.assertIn("so, from then on: v > 0", said["statement"])

    def test_a_moving_condition_that_is_only_concluded_is_still_refused(self):
        # What the goal concludes is shown, not assumed, so saying it there does not keep a given.
        head = 'from totum import *\nx = unknown("x")\nv = unknown("v")\n'
        for body, given in (
            ("lasts([(x, v), (v, 0)], always=[v > 0], so=[x > 5])", "x > 5"),
            ("happens(x > 10, [(x, v), (v, 0)], counts_down=11 - x, by=1)", "x > 10"),
            ("joined([], [(x, v), (v, 0)], start=[v > 0], always=[x > 0])", "x > 0"),
        ):
            with self.subTest(body=body[:7]), self.assertRaisesRegex(Invalid, "about a moving quantity"):
                check(head + theorem("goal", body, given), "physics")
        # Said as what the motion starts from, it is printed and kept.
        kept = check(head + theorem("goal", "joined([], [(x, v), (v, 0)], start=[v > 0, x > 0], always=[x > 0])",
                                    "x > 0"), "physics")
        self.assertIn("at first: ", kept["statement"])

    def test_a_kept_condition_is_the_same_formula_not_the_same_text(self):
        # totum prints the product a * b as "a b", which is also the name of another unknown.
        head = 'from totum import *\na = unknown("a")\nb = unknown("b")\nc = unknown("a b")\n'
        rates = "[(a, 1), (b, 0), (c, 1)]"
        goal = f"joined([], {rates}, start=[c > 0], always=[c >= 0])"
        with self.assertRaisesRegex(Invalid, "about a moving quantity"):
            check(head + theorem("goal", goal, "a * b > 0"), "physics")
        # The same condition again, in another order, in start or in throughout, is kept.
        for stated in (f"joined([], {rates}, start=[c > 0, b * a > 0], always=[c >= 0])",
                       f"joined([], {rates}, start=[c > 0], throughout=[b * a > 0], always=[c >= 0])"):
            with self.subTest(stated=stated):
                self.assertIn("a * b > 0", check(head + theorem("goal", stated, "a * b > 0"), "physics")["statement"])
        # The same formula over something else, or with another comparison, is another condition.
        for other in ("a / (1 + b**2) > 0", "a * b >= 0", "a * b != 0"):
            with self.subTest(other=other), self.assertRaisesRegex(Invalid, "about a moving quantity"):
                check(head + theorem("goal", f"joined([], {rates}, start=[c > 0, {other}], always=[c >= 0])", "a * b > 0"),
                      "physics")

    def test_a_constant_only_in_the_rates_and_two_joined_parts_match_proofs(self):
        head = 'from totum import *\ny = unknown("y")\nk = unknown("k")\n'
        # (d) k is in the rates only: nothing is given of it, and it is not in start or always.
        text = self.assertRoundTrip(head, "lasts([(y, k)], always=[], never_falls=[y >= 0], throughout=[k >= 0])",
                                    "[(y, k)], start=[y >= 0], throughout=[k >= 0], always=[y >= 0]")
        self.assertNotIn("never change", text)
        # (e) two parts joined with and, against a proof that shows both in the other order.
        both = "joined({}, [(y, 1)], start=[y >= 0], always=[y >= 0]) and joined({}, [(y, 1)], start=[y > 0], always=[y > 0])"
        opened = head.replace('k = unknown("k")\n', "") + theorem("goal", both.format("[]", "[]"))
        lemmas = (theorem("a", "lasts([(y, 1)], always=[], never_falls=[y >= 0])")
                  + theorem("b", "lasts([(y, 1)], always=[y > 0], never_falls=[])"))
        swapped = ("joined([b], [(y, 1)], start=[y > 0], always=[y > 0]) and joined([a], [(y, 1)], start=[y >= 0], always=[y >= 0])")
        proved = head.replace('k = unknown("k")\n', "") + lemmas + theorem("goal", swapped)
        result = check(opened, "physics")
        self.assertEqual(result["statement"].count("# Totum open goal v1"), 2)
        self.assertEqual(result["statement"], proof_statement(proved))

    def test_refuses_what_joined_does_not_take(self):
        head = self.UNKNOWNS
        rates = "[(y, 1), (u, 1)]"
        for goal, message in (
            (f"joined([lemma], {rates}, start=[y == 0], always=[y >= 0])", "empty list of theorems"),
            (f"joined({rates}, start=[y == 0], always=[y >= 0])", "an empty list, then the rates"),
            (f"joined([], {rates}, start=[y == 0], always=[y >= 0], once=[y >= 0])", "Remove once.*always"),
            (f"joined([], {rates}, start=[y == 0], always=[y >= 0], using=[y >= 0])", "Remove using.*their own helper"),
            (f"joined([], {rates}, start=[y == 0], always=[y >= 0], steps=3)", "Remove steps.*Use only start, always"),
            (f"joined([], {rates}, always=[y >= 0])", "both start=.*and always="),
            (f"joined([], {rates}, start=[y == 0])", "both start=.*and always="),
            (f"joined([], {rates}, start=[y == 0], always=[])", "both start=.*and always="),
            (f"joined([], {rates}, start=[y == 0], always=[y >= 0], always=[u >= 0])", "once"),
            (f"joined([], [(y, 0)], start=[y == 0], always=[u >= 0])", "nonzero rate"),
            (f"joined([], [(y, 1)], start=[y == 0], always=[u >= 0])", "at least one moving quantity"),
        ):
            with self.subTest(goal=goal), self.assertRaisesRegex(Invalid, message):
                check(head + "\nlemma = 1\n" * (goal.startswith("joined([lemma]")) + theorem("goal", goal), "physics")

    def test_joined_cannot_be_a_name(self):
        with self.assertRaisesRegex(Invalid, "do not shadow"):
            check('from totum import *\njoined = unknown("y")\n' + theorem("goal", "show(joined > 0)"), "physics")

    def test_the_starter_says_where_theorems_go(self):
        # totum 0.10 states no open motion goal, so this starter is text for the solver and totum does not run it.
        opened = self.both(self.UNKNOWNS, "", "[(y, 1), (u, 1)], start=[y == 0, u == 0], always=[u - y >= 0]")[0]
        starter = check(opened, "physics")["starter"]
        self.assertIn("The empty list in joined([], ...) is where your theorems go", starter)
        self.assertIn("return joined([], [(y, 1), (u, 1)], start=[y == 0, u == 0], always=[u - y >= 0])", starter)

    def test_astronomy_treats_joined_as_a_motion(self):
        head = """from totum import *
raw = use("interacting_bodies")
g = unknown("G", "m^3 kg^-1 s^-2")
m = unknown("M", "kg")
n = unknown("N", "kg")
x = unknown("x", "m")
v = unknown("v", "m/s")
planet = raw.body(m, [0], [0])
probe = raw.body(n, [x], [v])
pull = raw.gravity(g)
"""
        body = """    with given(g > 0, m > 0, n > 0, x > 0):
        force = pull(probe, planet)
        rates = [(x, v), (v, force[0] / n)]
        return joined([], rates, start=[x > 0, v > 0], always=[x > 0])
"""
        result = check(head + "@theorem\ndef escapes():\n" + body, "astronomy")
        self.assertIn("interacting_bodies.gravity", result["constructs"])
        self.assertIn("v changes at the rate", result["statement"])
        self.assertIn("at first: ", result["statement"])
        # Without gravity in the rates, the astronomy check refuses it, as for the other motion words.
        plain = """from totum import *
x = unknown("x")
v = unknown("v")
@theorem
def drifts():
    return joined([], [(x, v), (v, 0)], start=[x > 0, v > 0], always=[x > 0])
"""
        with self.assertRaisesRegex(Invalid, "gravity model"):
            check(plain, "astronomy")



def run_starter(starter):
    """The starter run as totum runs a solver's file, with its sorries shown."""
    with tempfile.TemporaryDirectory() as temp:
        source = Path(temp) / "starter.totum.py"
        source.write_text(starter, encoding="utf-8")
        return subprocess.run([sys.executable, "-m", "totum", "--sorries", str(source)], capture_output=True, text=True)


COMMENTED = '''"""Question: do x and y together stay positive?
Model: none, only the two given facts.
"""
from totum import *

# How far the cart is from the wall, in m.
x = unknown("x", "m")  # a trailing note
# How far it is from the door, in m.
y = unknown("y", "m")


# This comment belongs to the theorem and sits above it.
@theorem
def positive():
    """x and y add up to a positive length."""
    # Both are measured in metres.
    with given(
        x > 0,  # the cart is in front of the wall
        y > 0,  # and in front of the door
    ):
        # The sum of two positive lengths.
        return show(
            x + y > 0  # the claim
        )
    # after the return
# at the end of the file
'''

ENDING = ('@theorem\ndef positive():\n'
          '    # Goal: positive_goal() above, with the same given and the same claim.\n'
          '    # The solver moves the body of positive_goal into this theorem and proves it there.\n'
          '    return sorry("Prove the formal goal.")\n')


class FormalizeIntegral(unittest.TestCase):
    """An open goal may hold totum's definite integral, and prints it as an integral, not as its value."""

    HEAD = 'from totum import *\nu = unknown("u")\nb = unknown("b")\n'
    AREA = 'area = integral(u**2 / 2, [(u, 1)], by=u, start=0, end=b)\n'

    def test_an_integral_in_show_is_printed_and_matches_a_proof(self):
        opened = self.HEAD + self.AREA + theorem("area_under_a_line", "show(area <= b**2)", "b > 0")
        result = check(opened, "physics")
        self.assertIn("so: -integral(u du from 0 to b) + b**2 >= 0", result["statement"])
        self.assertIn("integral", result["constructs"])
        # A proof that names its unknowns in the other order numbers its atoms otherwise, and reads the same.
        swapped = opened.replace('u = unknown("u")\nb = unknown("b")\n', 'b = unknown("b")\nu = unknown("u")\n')
        self.assertEqual(result["statement"], proof_statement(swapped))

    def test_an_integral_written_in_the_goal_itself(self):
        opened = self.HEAD + theorem("g", "show(integral(u**3 / 3, [(u, 1)], by=u, start=0, end=b) >= 0)", "b > 0")
        result = check(opened, "physics")
        self.assertIn("so: integral(u**2 du from 0 to b) >= 0", result["statement"])
        self.assertEqual(result["statement"], proof_statement(opened))

    def test_an_integral_that_moves_with_a_motion(self):
        opened = self.HEAD + self.AREA + theorem(
            "grows", "lasts([(b, 1)], always=[b > 0], never_falls=[], so=[area > 0])")
        result = check(opened, "physics")
        self.assertIn("so, from then on: b > 0 and integral(u du from 0 to b) > 0", result["statement"])
        self.assertEqual(result["statement"], proof_statement(opened))

    def test_refuses_an_integral_written_otherwise(self):
        for call in ("integral(u**2 / 2, [(u, 1)], u, 0, b)",
                     "integral(u**2 / 2, [(u, 1)], by=u, start=0)",
                     "integral(u**2 / 2, [(u, 1)], by=u, start=0, end=b, over=u)"):
            with self.subTest(call=call), self.assertRaisesRegex(Invalid, "Write integral"):
                check(self.HEAD + f"area = {call}\n" + theorem("g", "show(area >= 0)", "b > 0"), "physics")

    def test_totum_refuses_what_its_integral_does_not_take(self):
        from totum.errors import ChemError
        with self.assertRaisesRegex(ChemError, "rate 1"):
            check(self.HEAD + self.AREA.replace("(u, 1)", "(u, 2)") + theorem("g", "show(area >= 0)", "b > 0"),
                  "physics")

    def test_a_division_or_a_root_of_the_parameter_needs_an_assumption_on_it(self):
        # docs/formalizations.md says which assumption: one on the parameter, not only on the fixed names.
        from totum.errors import ChemError
        cases = (
            ("integral(b / u, [(u, 1)], by=u, start=1, end=2)", "u > 0, b > 0", "division by u",
             "integral(-(1 / (u))**2 * b du from 1 to 2)"),
            ("integral(sqrt(u), [(u, 1)], by=u, start=1, end=b)", "u > 0, b > 1", "u >= 0",
             "integral((1/2) * (1 / (sqrt(u))) du from 1 to b)"),
        )
        for call, given, refusal, rendered in cases:
            with self.subTest(call=call):
                opened = self.HEAD + theorem("g", f"show({call} >= 0)", given)
                self.assertIn(f"so: {rendered} >= 0", check(opened, "physics")["statement"])
                only_b = self.HEAD + theorem("g", f"show({call} >= 0)", given.replace("u > 0, ", ""))
                with self.assertRaisesRegex(ChemError, refusal):
                    check(only_b, "physics")

    def test_integral_cannot_be_a_name(self):
        with self.assertRaisesRegex(Invalid, "shadow"):
            check(self.HEAD + "integral = u\n" + theorem("g", "show(integral >= 0)"), "physics")


class KeptComments(unittest.TestCase):
    """The published starter is the author's own text: comments, docstrings and line breaks stay."""

    def test_comments_header_docstring_and_line_breaks_stay(self):
        starter = check(COMMENTED, "physics")["starter"]
        for kept in ('"""Question: do x and y together stay positive?\nModel: none, only the two given facts.\n"""\n'
                     "from totum import *\n",
                     "# How far the cart is from the wall, in m.\nx = unknown(\"x\", \"m\")  # a trailing note\n",
                     "    # Both are measured in metres.\n    with given(\n        x > 0,  # the cart is in front of the wall\n"
                     "        y > 0,  # and in front of the door\n    ):\n        # The sum of two positive lengths.\n"
                     "        return show(\n            x + y > 0  # the claim\n        )\n    # after the return\n"
                     "# at the end of the file\n"):
            self.assertIn(kept, starter)
        self.assertNotIn("What positive has to show", starter)
        # The comment above the decorator stays above the goal function, which replaces @theorem and def.
        self.assertIn("# This comment belongs to the theorem and sits above it.\ndef positive_goal():\n"
                      '    """x and y add up to a positive length."""\n', starter)
        self.assertTrue(starter.endswith("\n\n\n" + ENDING), starter[-300:])
        self.assertEqual(starter.count("@theorem"), 1)

    def test_a_sourced_range_in_given_keeps_its_units_and_comments(self):
        # given may state a range with quantity("..."): the starter keeps it as written, with its comments, the
        # goal stays unit-free, and the published code is still the code that was checked.
        program = ('from totum import *\n# pressure in the vessel, in Pa\ny = unknown("Y", "Pa")\n'
                   'cap = unknown("cap", "Pa")  # what the vessel takes, in Pa\n\n\n@theorem\ndef under():\n'
                   '    """Twice the pressure stays within what the vessel takes."""\n    with given(\n'
                   '        y >= quantity("300000 Pa"),   # measured range, low end\n'
                   '        y <= quantity("3000000 Pa"),  # measured range, high end\n'
                   '        cap >= quantity("6000000 Pa"),\n        cap <= quantity("6000000 Pa"),\n    ):\n        return show(y * exact("2") <= cap)\n')
        result = check(program, "physics")
        kept = program.split("@theorem")[0] + "def under_goal():\n" + program.split("def under():\n")[1]
        self.assertTrue(result["starter"].startswith(kept), result["starter"])
        self.assertIn("Y - 300000 >= 0", result["statement"])
        self.assertNotIn("quantity", result["statement"])
        self.assertEqual(result["statement"], proof_statement(program))
        # The same range on one line of its colon is moved down, not rewritten.
        one_line = program.replace("    ):\n        return", "    ): return")
        self.assertIn('        cap <= quantity("6000000 Pa"),\n    ):\n        return show(', check(one_line, "physics")["starter"])

    def test_statement_and_constructs_do_not_depend_on_the_comments(self):
        plain = ('from totum import *\nx = unknown("x", "m")\ny = unknown("y", "m")\n@theorem\ndef positive():\n'
                 "    with given(x > 0, y > 0):\n        return show(x + y > 0)\n")
        commented, bare = check(COMMENTED, "physics"), check(plain, "physics")
        for key in ("theorem", "statement", "constructs"):
            self.assertEqual(commented[key], bare[key])
        self.assertEqual(commented["statement"], proof_statement(COMMENTED))

    def test_gives_the_default_docstring_when_there_is_none(self):
        program = ('from totum import *\n# metres\nx = unknown("x", "m")\n@theorem\ndef positive():\n'
                   "    # why x is positive\n    with given(x > 0):\n        return show(x + x > 0)\n")
        starter = check(program, "physics")["starter"]
        self.assertIn('# metres\nx = unknown("x", "m")\n\n\ndef positive_goal():\n'
                      '    """What positive has to show. Move this body into the theorem and prove it there."""\n'
                      "    # why x is positive\n    with given(x > 0):\n        return show(x + x > 0)\n", starter)

    def test_header_docstring_before_or_after_the_import(self):
        body = 'x = unknown("x")\n@theorem\ndef positive():\n    with given(x > 0):\n        return show(x > 0)\n'
        for name, program in (("before", '"""Header."""\nfrom totum import *\n' + body),
                              ("after", 'from totum import *\n"""Header."""\n' + body)):
            with self.subTest(name):
                result = check(program, "physics")
                self.assertTrue(result["starter"].startswith(program.split("x = unknown")[0]), result["starter"])
                self.assertEqual(result["statement"], proof_statement(program))
        # Without the import there is no place for it to stay a docstring.
        with self.assertRaisesRegex(Invalid, "right after the docstring"):
            check('"""Header."""\n' + body, "physics")

    def test_starter_without_an_import_gets_one(self):
        program = '# note\nx = unknown("x")\n@theorem\ndef positive():\n    return show(x * x >= 0)\n'
        self.assertTrue(check(program, "physics")["starter"].startswith("from totum import *\n\n# note\nx = unknown"))

    def test_only_two_docstrings_are_taken_and_no_other_bare_string(self):
        head = "from totum import *\n"
        tail = "@theorem\ndef positive():\n    return show(x * x >= 0)\n"
        for name, program in (
                ("a second header string", head + '"""one"""\n"""two"""\nx = unknown("x")\n' + tail),
                ("a string between assignments", head + 'x = unknown("x")\n"""loose"""\ny = x\n' + tail),
                ("a string in the goal", head + 'x = unknown("x")\n@theorem\ndef positive():\n    with given(x > 0):\n'
                 '        """not here"""\n        return show(x > 0)\n'),
                ("a string after the docstring", head + 'x = unknown("x")\n@theorem\ndef positive():\n    """a"""\n    """b"""\n'
                 "    return show(x * x >= 0)\n"),
                ("an f-string for a docstring", head + 'x = unknown("x")\n@theorem\ndef positive():\n    f"""{x}"""\n'
                 "    return show(x * x >= 0)\n")):
            with self.subTest(name), self.assertRaisesRegex(Invalid, "one named assignment per line"):
                check(program, "physics")

    def test_the_refusal_names_the_docstrings_that_are_allowed(self):
        program = 'from totum import *\n"""one"""\n"""two"""\nx = unknown("x")\n@theorem\ndef g():\n    return show(x * x >= 0)\n'
        with self.assertRaisesRegex(Invalid, "docstring at the top of the file and one at the start of the theorem"):
            check(program, "physics")

    def test_the_theorem_docstring_becomes_the_goal_docstring(self):
        program = ('from totum import *\nx = unknown("x")\n@theorem\ndef positive():\n    """Squares are not negative."""\n'
                   "    return show(x * x >= 0)\n")
        result = check(program, "physics")
        self.assertIn('def positive_goal():\n    """Squares are not negative."""\n    return show(x * x >= 0)\n',
                      result["starter"])
        self.assertNotIn("Move this body", result["starter"])
        self.assertEqual(result["statement"], proof_statement(program))

    def test_the_starter_runs_in_totum_and_a_proof_matches_the_statement(self):
        # With an instance the starter is the author's text with its return stated, and totum runs it.
        instance = COMMENTED.replace("@theorem\n", '@theorem(example=[x == quantity("1 m"), y == quantity("2 m")])\n')
        self.assertNotEqual(instance, COMMENTED)
        goal = check(instance, "physics")
        self.assertIn('with stated("Prove the formal goal."):', goal["starter"])
        self.assertIn("# How far the cart is from the wall, in m.\n", goal["starter"])
        run = run_starter(goal["starter"])
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("Prove the formal goal", run.stdout + run.stderr)
        # A proof of the same goal, written without any comment, prints the pinned statement.
        proof = ('from totum import *\nx = unknown("x", "m")\ny = unknown("y", "m")\n@theorem\ndef positive():\n'
                 "    with given(x > 0, y > 0):\n        return show(x + y > 0)\n")
        self.assertEqual(proof_statement(proof), goal["statement"])

    def test_a_starter_with_no_instance_is_the_old_goal_function_which_totum_does_not_run(self):
        # totum 0.10 refuses a goal function that no theorem calls, and a theorem that checks nothing. So only a
        # goal with an instance has a starter that runs; accept() refuses the others.
        run = run_starter(check(COMMENTED, "physics")["starter"])
        self.assertEqual(run.returncode, 1)
        self.assertIn("never called by a theorem", run.stdout + run.stderr)

    def test_crlf_lines_are_read_as_lf(self):
        crlf = COMMENTED.replace("\n", "\r\n")
        self.assertEqual(check(crlf, "physics"), check(COMMENTED, "physics"))
        self.assertNotIn("\r", check(crlf, "physics")["starter"])

    def test_no_newline_at_the_end_and_a_comment_after_the_return(self):
        program = 'from totum import *\nx = unknown("x")\n@theorem\ndef positive():\n    return show(x * x >= 0)  # ok'
        self.assertIn("    return show(x * x >= 0)  # ok\n\n\n@theorem", check(program, "physics")["starter"])

    def test_one_line_and_semicolon_bodies_go_on_lines_of_their_own(self):
        head = 'from totum import *\nx = unknown("x")\n'
        default = '    """What positive has to show. Move this body into the theorem and prove it there."""\n'
        for name, program, expected in (
                ("one line", head + "@theorem\ndef positive(): return show(x * x >= 0)  # square\n",
                 "def positive_goal():\n" + default + "    return show(x * x >= 0)  # square\n"),
                ("semicolons", head + "@theorem\ndef positive(): y = x * x; return show(y >= 0)\n",
                 default + "    y = x * x\n    return show(y >= 0)\n"),
                ("with on one line", head + "@theorem\ndef positive():\n    with given(x > 0): return show(x > 0)\n",
                 "    with given(x > 0):\n        return show(x > 0)\n"),
                ("backslash", head + "@theorem\ndef positive():\\\n    return show(x * x >= 0)\n",
                 default + "    return show(x * x >= 0)\n"),
                ("docstring and a wide letter", head + '@theorem\ndef positive(): """é"""; return show(x * x >= 0)\n',
                 '    """é"""\n    return show(x * x >= 0)\n')):
            with self.subTest(name):
                starter = check(program, "physics")["starter"]
                self.assertIn(expected, starter)

    def test_comments_inside_brackets_and_continuation_lines_stay(self):
        program = ('from totum import *\nx = unknown("x", "m")\ny = (\n    x  # first\n    + x  # second\n)\n'
                   '@theorem\ndef positive():\n    with given(x > 0):\n        total = x + \\\n            x\n'
                   '        return show(\n            # inside the brackets\n            total + y > 0\n        )\n')
        starter = check(program, "physics")["starter"]
        for kept in ("y = (\n    x  # first\n    + x  # second\n)\n", "total = x + \\\n            x\n",
                     "show(\n            # inside the brackets\n            total + y > 0\n        )\n"):
            self.assertIn(kept, starter)

    def test_multiline_strings_odd_indentation_and_decorator_spacing(self):
        program = ('from totum import *\nx = unknown("x", """m""")\nu = unknown(\n"u",\n"m")\n'
                   '@ theorem  # about the theorem\n# more\ndef  positive ( ) :  # about the goal\n  """Two spaces\n  in."""\n'
                   "  with given(x > 0, u > 0):\n    return show(x + u > 0)\n")
        starter = check(program, "physics")["starter"]
        self.assertIn('x = unknown("x", """m""")\nu = unknown(\n"u",\n"m")\n', starter)
        self.assertIn("# about the theorem\n# more\ndef positive_goal():  # about the goal\n"
                      '  """Two spaces\n  in."""\n  with given(x > 0, u > 0):\n    return show(x + u > 0)\n', starter)

    def test_letters_outside_ascii_in_comments_stay_where_they_are(self):
        program = ('from totum import *\nx = unknown("x", "m")  # λ=2 mm², Å, naïve\n@theorem\n'
                   'def positive(): return show(x * x >= 0)  # ² of x\n')
        starter = check(program, "physics")["starter"]
        self.assertIn("# λ=2 mm², Å, naïve\n", starter)
        self.assertIn("    return show(x * x >= 0)  # ² of x\n", starter)

    def test_a_joined_goal_keeps_the_comment_about_the_empty_list(self):
        program = ('from totum import *\ny = unknown("y")\nu = unknown("u")\n@theorem\ndef climbs():\n'
                   '    """y stays below u."""\n    # the start\n    return joined([], [(y, 1), (u, 1)], start=[y == 0, u == 0], '
                   'always=[u - y >= 0])\n')
        starter = check(program, "physics")["starter"]
        self.assertIn('    """y stays below u."""\n    # the start\n    # The empty list in joined([], ...) is where '
                      "your theorems go: prove each step in a theorem\n    # above, then name them there, as in "
                      "joined([step_one, step_two], ...).\n    return joined(", starter)

    def test_the_published_code_is_the_checked_code(self):
        from formalize import require_same_code
        reference = ('from totum import *\nx = unknown("x")\n\n\ndef g_goal():\n    """What g has to show."""\n'
                     "    with given(x > 0):\n        return show(x > 0)\n\n\n@theorem\ndef g():\n    return sorry(\"p\")\n")
        # Comments, docstrings, quotes, brackets and line breaks are not code.
        same = ('"""Header."""\nfrom totum import *\n# c\nx = unknown(\'x\')\n\n\ndef g_goal():\n    """Mine."""\n'
                "    with given(\n        x > 0,\n    ):\n        return (show(x > 0))\n\n\n@theorem\ndef g():\n    return sorry('p')\n")
        require_same_code(same, reference)
        for altered in (same.replace("x > 0,", "x > 1,"), same.replace("(show(x > 0))", "(show(x > 0) and show(x > 0))"),
                        same.replace("# c\n", "y = 2\n"), same.replace("from totum import *", "from os import *"),
                        same.replace('"""Mine."""', '"""Mine."""\n    z = 1'), same + "import os\n",
                        same.replace("@theorem\ndef g", "def g")):
            with self.subTest(altered=altered[-60:]), self.assertRaisesRegex(Invalid, "differs from the program that was checked"):
                require_same_code(altered, reference)
        with self.assertRaisesRegex(Invalid, "differs from the program that was checked"):
            require_same_code("def (:\n", reference)

    def test_the_starter_is_refused_when_it_would_differ_from_the_checked_program(self):
        import formalize
        original = formalize.kept_starter
        try:
            formalize.kept_starter = lambda *args: original(*args).replace("def positive_goal():\n", "def positive_goal():\n    import os\n")
            with self.assertRaisesRegex(Invalid, "differs from the program that was checked"):
                check(COMMENTED, "physics")
        finally:
            formalize.kept_starter = original

    def test_refuses_hidden_and_control_characters(self):
        for name, character in (("right-to-left override", "‮"), ("zero-width space", "​"),
                                ("byte order mark", "﻿"), ("line separator", " "),
                                ("paragraph separator", " "), ("escape", "\x1b"), ("null", "\x00"),
                                ("form feed", "\x0c"), ("a lone carriage return", "\r"), ("next line", "\x85"),
                                ("lone surrogate", "\ud800"), ("bidi isolate", "⁦")):
            program = f'from totum import *\n# note {character} here\nx = unknown("x")\n@theorem\ndef g():\n    return show(x * x >= 0)\n'
            with self.subTest(name), self.assertRaisesRegex(Invalid, r"Line 2 has a hidden or control character \(U\+[0-9A-F]{4}"):
                check(program, "physics")

    def test_letters_and_signs_outside_ascii_are_fine_in_comments_and_docstrings(self):
        program = ('from totum import *\n"""Ωm ≈ 0.3, ε₀, m², naïve 日本"""\nx = unknown("x")  # π\n@theorem\n'
                   'def g():\n    """É"""\n    return show(x * x >= 0)\n')
        self.assertIn("日本", check(program, "physics")["starter"])

    def test_tabs_are_kept_as_written(self):
        program = 'from totum import *\nx = unknown("x")\n@theorem\ndef g():\n\t# tab\n\treturn show(x * x >= 0)\n'
        self.assertIn("\t# tab\n\treturn show(x * x >= 0)\n", check(program, "physics")["starter"])

    def test_refuses_an_encoding_line_because_it_can_turn_a_comment_into_code(self):
        # With "# coding: utf-7", Python reads the file as UTF-7, so a comment such as "# +AAo-import os" decodes to a new
        # line with code when the file is read from disk, although it looked like a comment to the checker.
        body = 'from totum import *\nx = unknown("x")\n@theorem\ndef g():\n    return show(x * x >= 0)\n'
        for name, program in (
                ("first line", "# coding: utf-7\n" + body),
                ("second line", "# note\n# -*- coding: utf-7 -*-\n" + body),
                ("equals sign", "# vim: set fileencoding=utf-7 :\n" + body),
                ("after a header", "#!/usr/bin/env python\n# coding=latin-1\n" + body),
                ("the attack", "# coding: utf-7\n# +AAoAIw-\n" + body)):
            with self.subTest(name), self.assertRaisesRegex(Invalid, "encoding"):
                check(program, "physics")
        # The word on its own, in the third line or in code, does nothing; nor does a type comment.
        for fine in (body + "# coding: utf-7\n", "# note\n# note\n# coding: utf-7\n" + body,
                     body.replace('"x")', '"x")  # coding: utf-7'), "# type: ignore\n" + body):
            check(fine, "physics")
        # And the starter itself is held to the same rule.
        from formalize import require_no_encoding
        with self.assertRaisesRegex(Invalid, "encoding"):
            require_no_encoding("# coding: utf-7\nx = 1\n")
        require_no_encoding("x = 1\ny = 2\n# coding: utf-7\n")


def strip_non_code(src):
    """stripNonCode of pol-golang-backend internal/catalog/substance.go (at edee60a), line for line: what the
    backend's gates take to be code."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c == "#":
            while i < n and src[i] != "\n":
                i += 1
        elif c in "\"'" and src.startswith(c * 3, i):
            end = src.find(c * 3, i + 3)
            i = n if end < 0 else end + 3
            out.append('""')
        elif c in "\"'":
            start = i
            i += 1
            while i < n and src[i] != c and src[i] != "\n":
                if src[i] == "\\":
                    i += 1
                i += 1
            if i < n and src[i] == c:
                i += 1
            out.append(src[start:min(i, n)])
        else:
            out.append(c)
            i += 1
    return "".join(out)


TRIPLE = ('"""', "'''")


def code_as_python_reads_it(src):
    """The same, from Python's own tokens: comments gone, each triple-quoted string emptied, the rest as it is."""
    starts = [0]
    for line in src.split("\n"):
        starts.append(starts[-1] + len(line) + 1)
    out, done = [], 0
    for token in tokenize.generate_tokens(io.StringIO(src).readline):
        if token.type not in (tokenize.COMMENT, tokenize.STRING):
            continue
        start, end = (starts[row - 1] + column for row, column in (token.start, token.end))
        body = token.string.lstrip("rRbBuUfF")
        if token.type == tokenize.COMMENT:
            new = ""
        elif body.startswith(TRIPLE):
            new = token.string[:len(token.string) - len(body)] + '""'
        else:
            continue
        out.append(src[done:start] + new)
        done = end
    return "".join(out) + src[done:]


def with_docstrings(header, goal):
    return (f'{header}\nfrom totum import *\nx = unknown("x")  # a number\n@theorem\ndef g():\n    {goal}\n'
            "    return show(x * x >= 0)\n")


PLAIN = '"""t"""'


class TheSiteReadsTheSameCode(unittest.TestCase):
    """The site's gates read the starter with comments and triple-quoted strings blanked. Nothing written in a
    comment or a docstring may count there as code."""

    def assert_blanked_as_python_reads_it(self, starter):
        stripped = strip_non_code(starter)
        self.assertEqual(stripped, code_as_python_reads_it(starter), starter)
        return stripped

    def test_a_docstring_is_one_string_in_triple_quotes(self):
        smuggle = 'use("kinetics") unknown("m", "kg") lasts('
        for name, text in (("single quotes", f"'{smuggle}'"), ("double quotes", '"use(x) lasts("'),
                           ("two strings joined", f'''"""a""" '{smuggle}\''''),
                           ("joined in brackets", '("""a"""  # c\n \'b\')')):
            for where, program in (("header", with_docstrings(text, PLAIN)),
                                   ("theorem", with_docstrings(PLAIN, text))):
                with self.subTest(name, where=where), self.assertRaisesRegex(Invalid, "triple quotes"):
                    check(program, "physics")

    def test_refuses_a_string_that_would_end_the_blanking_early(self):
        smuggle = ' use("kinetics") lasts( '
        for name, text in (("escaped quote", r'"""a \"""' + smuggle + '"""'),
                           ("escaped quote in single triple", r"'''a \'''" + smuggle + "'''"),
                           ("escaped quote at the end", r'"""say \""""'),
                           ("raw string", r'r"""a \"""' + smuggle + '"""')):
            for where, program in (("header", with_docstrings(text, PLAIN)),
                                   ("theorem", with_docstrings(PLAIN, text))):
                with self.subTest(name, where=where), self.assertRaisesRegex(Invalid, "closing quotes"):
                    check(program, "physics")
        in_code = ('from totum import *\nx = unknown("x", "m")\n@theorem\ndef g():\n'
                   r'    with given(x > 0, example=[x == quantity("""1 \""" m""")]):' '\n        return show(x + x > x)\n')
        with self.assertRaisesRegex(Invalid, "closing quotes"):
            check(in_code, "physics")

    def test_refuses_f_strings(self):
        program = ('from totum import *\nx = unknown("x", "m")\n@theorem\ndef g():\n'
                   '    with given(x > 0, example=[x == quantity(f"{1} m")]):\n        return show(x + x > x)\n')
        with self.assertRaisesRegex(Invalid, "f-string"):
            check(program, "physics")

    def test_the_other_triple_quote_and_quotes_inside_are_fine(self):
        for text in ('''"""the \'\'\' mark, a "word", a ' and \\\\ and ""two"" # no comment"""''',
                     """'''the \""" mark and "one" '''""", r'r"""\alpha mark"""', 'u"""mark"""'):
            with self.subTest(text):
                starter = check(with_docstrings(text, text), "physics")["starter"]
                self.assertNotIn("mark", self.assert_blanked_as_python_reads_it(starter))

    def test_quotes_in_comments_change_nothing(self):
        for comment in ("it's", 'a " b', '""" open', "''' open", r'\""" use("kinetics")', '"""a""" lasts(', "'", '"'):
            with self.subTest(comment):
                program = with_docstrings(PLAIN, PLAIN).replace("# a number", "# " + comment)
                program = program.replace("    return", f"    # {comment}\n    return") + f"# {comment}\n"
                stripped = self.assert_blanked_as_python_reads_it(check(program, "physics")["starter"])
                self.assertNotIn("kinetics", stripped)
                self.assertNotIn("open", stripped)

    def test_random_docstrings_and_comments_never_reach_the_code(self):
        pieces = ['"', '""', '"""', "'", "'''", "\\", "\\\\", "#", " ", " ", "\n", "Qz"]
        rng, accepted = random.Random(11), 0
        for _ in range(4000):
            words = ["".join(rng.choice(pieces) for _ in range(rng.randrange(8))) for _ in range(3)]
            quotes = [rng.choice(['"""', "'''", '"""', '"', "'"]) for _ in range(2)]
            header, goal = (f"{q}Qz{w}Qz{q}" for q, w in zip(quotes, words))
            comment = "# Qz" + words[2].replace("\n", " ")
            program = with_docstrings(header, goal).replace("# a number", comment) + comment + "\n"
            try:
                starter = check(program, "physics")["starter"]
            except (Invalid, SyntaxError):
                continue
            accepted += 1
            self.assertNotIn("Qz", self.assert_blanked_as_python_reads_it(starter), program)
        self.assertGreater(accepted, 100)


class StarterSize(unittest.TestCase):
    """The site takes a checked starter of at most 32 KiB (checkedResultOK); a longer one is never stored."""

    def test_a_program_at_the_size_limit_is_accepted(self):
        program = 'from totum import *\nx = unknown("x")\n@theorem\ndef g():\n    return show(x * x >= 0)\n'
        program += "# " + "c" * ((16 << 10) - len(program) - 3) + "\n"
        starter = check(program, "physics")["starter"]
        self.assertGreater(len(starter.encode()), 16 << 10)
        self.assertLessEqual(len(starter.encode()), 32 << 10)

    def test_refuses_a_starter_the_site_would_not_take(self):
        # Every statement on the line of a deeply indented with gets that indentation when it is moved down.
        body = "; ".join(f"a{n} = x" for n in range(40))
        total = " + ".join(f"a{n}" for n in range(40))
        program = ('from totum import *\nx = unknown("x")\n@theorem\ndef g():\n' + " " * 2000
                   + f"with given(x > 0): {body}; return show({total} > 0)\n")
        with self.assertRaisesRegex(Invalid, "over 32 KiB: .*indent"):
            check(program, "physics")



class UnreadableSaysWhy(unittest.TestCase):
    """A goal totum cannot read is refused with totum's words and the fix, not one sentence for every cause
    (team#92). The two cases are the pipeline's own repairs of 18 Dec, cut down."""

    def refusal(self, program):
        from formalize import unreadable
        try:
            check(program, "physics")
        except Invalid:
            raise
        except Exception as error:  # what main() catches
            return unreadable(error)
        self.fail("the program was accepted")

    def test_a_unit_written_with_a_star(self):
        program = ('from totum import *\nhbar = unknown("hbar", "J*s")\nx = unknown("x")\n\n@theorem\ndef g():\n'
                   '    with given(x > 0, hbar > quantity("0 J s")):\n        return show(x * x > 0)\n')
        why = self.refusal(program)
        self.assertIn("cannot read 'J*s' in the unit 'J*s'", why)
        self.assertIn('as "J s"', why)
        self.assertTrue(why.startswith("Totum could not read the goal: "), why)

    def test_a_square_root_above_the_given(self):
        program = ('from totum import *\nT = unknown("T", "N")\nrho = unknown("rho", "kg/m")\nb = sqrt(T * rho)\n\n'
                   '@theorem\ndef g():\n    with given(T > 0, rho > 0):\n        return show(b * b > 0)\n')
        why = self.refusal(program)
        self.assertIn("does not hold in every case", why)
        self.assertIn("Lines above the theorem are read before its with given(...)", why)

    def test_the_error_fits_the_api_and_internals_stay_plain(self):
        from totum.errors import ChemError
        from formalize import COULD_NOT_READ, MAX_ERROR_BYTES, unreadable
        long = unreadable(ChemError("cannot read 'é" + "x" * 2000 + "' in the unit 'q'"))
        self.assertLessEqual(len(long.encode("utf-8")), MAX_ERROR_BYTES)
        self.assertTrue(long.endswith("not with * or a dot."), long)
        self.assertIn("...", long)
        self.assertEqual(unreadable(TypeError("'NoneType' object is not callable")), COULD_NOT_READ)
        self.assertEqual(unreadable(ChemError("")), COULD_NOT_READ)
        self.assertEqual(unreadable(SyntaxError("invalid syntax", ("<unknown>", 3, 1, "x ="))),
                         "Totum could not read the goal: Python could not read line 3: invalid syntax.")

    def test_a_refusal_that_is_too_long_is_cut_to_what_the_api_takes(self):
        # A counterexample can spell out many unknowns, and the API refuses a checker error over 500 bytes.
        import formalize
        from unittest import mock
        said = "The goal is false as stated: the case is " + ", ".join(f"v{i} == 1/3" for i in range(300)) + " é"
        with tempfile.TemporaryDirectory() as folder:
            job, out = Path(folder, "job.json"), Path(folder, "out.json")
            job.write_text(json.dumps({"program": "", "topic": "physics", "lease": "l"}), encoding="utf-8")
            with mock.patch.object(formalize, "check", side_effect=Invalid(said)), \
                    mock.patch.object(sys, "argv", ["formalize.py", str(job), str(out)]):
                formalize.main()
            result = json.loads(out.read_text(encoding="utf-8"))
        self.assertLessEqual(len(result["error"].encode("utf-8")), formalize.MAX_ERROR_BYTES)
        self.assertTrue(result["error"].startswith("The goal is false as stated"))
        self.assertEqual(result["lease"], "l")


@unittest.skipUnless(TELLS, "the totum installed here has no tells yet")
class Tells(unittest.TestCase):
    """Whether one method tells how a motion ends: a goal that has the answers, and not the method."""

    HEAD = """from totum import *
x = unknown("x")
w = unknown("w")
a = unknown("a")
N = unknown("N")
R = unknown("R")
gets_away = ending("it goes past every mark", says(once=[x > N], always=[x > N], for_each=[N]))
near = says(always=[x <= R])
stays = ending("it stays behind a mark", near, some=[R])
"""
    GOAL = "tells([(x, w)], start=[x == a], endings=[gets_away, stays])"
    LEMMAS = """

@theorem
def it_gets_past():
    with given(w > 0):
        return happens(x > N, [(x, w)], counts_down=N + 1 - x, by=w)


@theorem
def and_stays_past():
    with given(w > 0):
        return lasts([(x, w)], always=[x > N])


@theorem
def it_stays_behind():
    with given(w <= 0):
        return lasts([(x, w)], always=[], never_falls=[x <= R])
"""
    METHOD = ("asks(w > 0, answers(gets_away, [it_gets_past, and_stays_past]), "
              "answers(stays, [it_stays_behind], some=[(R, a)]))")

    def goal(self, goal=None, head=None, given=""):
        return check((head or self.HEAD) + theorem("goal", goal or self.GOAL, given), "physics")

    def proof(self, method, more=""):
        told = self.GOAL[:-1] + f", method={method}{more})"
        return self.HEAD + self.LEMMAS + theorem("goal", told)

    def test_a_proof_with_any_method_matches_the_goal(self):
        pinned = self.goal()["statement"]
        self.assertIn("there is one method of exact steps, the same for every such start", pinned)
        self.assertIn("the answer 'it stays behind a mark' says that there is a number R", pinned)
        self.assertEqual(pinned, proof_statement(self.proof(self.METHOD)))
        # Another method, which keeps a number in mind and counts it down first, answers the same question.
        longer = f"asks(n >= 1, goes_on([(n, n - 1)]), {self.METHOD})"
        head = 'n = unknown("n")\n'
        program = self.proof(longer, ", begins=[(n, a**2)], keeps=[n >= 0], counts_down=n, by=1")
        self.assertEqual(pinned, proof_statement(program.replace("\n\n@theorem", "\n" + head + "\n\n@theorem", 1)))

    def test_the_judge_takes_such_a_proof_and_no_other(self):
        pinned = self.goal()["statement"]
        with tempfile.TemporaryDirectory() as temp:
            for name, program, good in (
                ("right", self.proof(self.METHOD), True),
                ("other", self.proof(self.METHOD).replace("says(always=[x <= R])", "says(always=[x <= R + 1])")
                 .replace("never_falls=[x <= R]", "never_falls=[x <= R + 1]"), False),
            ):
                source = Path(temp) / f"{name}.totum.py"
                source.write_text(program, encoding="utf-8")
                proofs = source.with_suffix(".json")
                subprocess.run([sys.executable, "-m", "totum", "--no-sorry", "--proofs", str(proofs), str(source)],
                               check=True, capture_output=True)
                said = check_isolated(proofs, "goal", open_goal=True)
                self.assertEqual(said.get("problems"), [], said)
                self.assertEqual([one["text"] for one in said["found"]] == [pinned], good)

    def test_solved_pieces_put_together_answer_the_whole_question(self):
        # Each piece is the same question for a part of the starts. One question tells which piece a start is in.
        pieces = [("moving_out", "w > 0", "[gets_away]", "answers(gets_away, [it_gets_past, and_stays_past])"),
                  ("not_moving_out", "w <= 0", "[stays]", "answers(stays, [it_stays_behind], some=[(R, a)])")]
        told = "tells([(x, w)], start=[x == a], endings={}{})"
        solved = "\n\n".join(theorem(name, told.format(which, f", method={method}"), given) for name, given, which, method in pieces)
        whole = theorem("goal", self.GOAL[:-1] + ", method=asks(w > 0, goes_by(moving_out), goes_by(not_moving_out)))")
        program = self.HEAD + self.LEMMAS + "\n\n" + solved + "\n\n" + whole
        self.assertEqual(self.goal()["statement"], proof_statement(program))
        for name, given, which, _ in pieces:  # Each piece is a goal of its own here, which its answer matches.
            unused = "stays = " if which == "[gets_away]" else "gets_away = "
            head = "".join(line for line in self.HEAD.splitlines(keepends=True) if not line.startswith(unused))
            head = head.replace("near = says(always=[x <= R])\n", "").replace('R = unknown("R")\n', "") if which == "[gets_away]" else (
                head.replace('N = unknown("N")\n', ""))
            piece = check(head + theorem(name, told.format(which, ""), given), "physics")["statement"]
            until = program[:program.index(f"def {name}()")]
            alone = until + program[len(until):].split("\n\n")[0] + "\n"
            self.assertEqual(piece, proof_statement(alone))
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "whole.totum.py"
            source.write_text(program, encoding="utf-8")
            proofs = source.with_suffix(".json")
            subprocess.run([sys.executable, "-m", "totum", "--no-sorry", "--proofs", str(proofs), str(source)],
                           check=True, capture_output=True)
            said = check_isolated(proofs, "goal", open_goal=True)
            self.assertEqual([one["text"] for one in said["found"]], [self.goal()["statement"]])

    def test_the_starter_says_what_is_left_to_give(self):
        starter = self.goal()["starter"]
        self.assertIn("# The goal has the answers, and no method.", starter)
        self.assertIn("return tells([(x, w)], start=[x == a], endings=[gets_away, stays])", starter)
        self.assertIn("sorry(", starter)

    def test_what_is_given_of_the_start_is_printed_and_of_what_moves_is_not(self):
        said = self.goal(given="w > 2, x > 5")["statement"]
        self.assertIn("given: w - 2 > 0", said)
        self.assertNotIn("5", said)

    def test_refuses_what_is_no_question(self):
        for goal, message in (
            ("tells([(x, w)], start=[x == a], endings=[gets_away, stays], method=3)", "Use only start, endings and example"),
            ("tells([(x, w)], start=x == a, endings=[gets_away, stays])", "Give start in tells, as a list"),
            ("tells([(x, w)], start=[x == a], endings=[gets_away][:0] or stays)", "Give endings in tells, as a list"),
            ("tells([(x, w)], start=[x == a], endings=[gets_away, stays, w])", r"Write ending\(...\) there, or the name of one"),
            ("tells([(x, w)], start=[x == a], endings=[gets_away, stays, near])", r"Write ending\(...\) there"),
            ("tells([(x, w)], start=[x == a], endings=[gets_away, stays, ending('it: ends', near)])", "in plain words"),
            ("tells([(x, w)], start=[x == a], endings=[gets_away, stays, ending('it ends')])", "Give each ending a name"),
            ("tells([(x, w)], start=[x == a], endings=[gets_away, stays, ending('it ends', says())])", "Say what each answer means"),
            ("tells([(x, 0 * w)], start=[x == a], endings=[gets_away, stays])", "nonzero rate"),
        ):
            with self.subTest(goal=goal), self.assertRaisesRegex(Invalid, message):
                self.goal(goal)

    def test_refuses_a_question_whose_words_mean_nothing(self):
        for goal in (
            "tells([(x, w)], start=[x >= a], endings=[gets_away, stays])",
            "tells([(x, w)], start=[x == a, x == w], endings=[gets_away, stays])",
            "tells([(x, w)], start=[x == a], endings=[gets_away, stays, ending('it ends', says(always=[x > N]), some=[N])])",
            "tells([(x, w)], start=[x == a], endings=[gets_away, stays, gets_away])",
        ):
            with self.subTest(goal=goal), self.assertRaises((Invalid, certificates.Refused)):
                self.goal(goal)


class ProofsWithMoreInThem(unittest.TestCase):
    def test_what_only_a_proof_uses_does_not_hide_what_it_shows(self):
        # What decays stays above zero. The proof rests on e to the power k t, and its statement does not have it.
        head = ('from totum import *\nx = unknown("x")\nk = unknown("k")\nc = unknown("c")\nt = unknown("t")\n'
                "fades = [(x, -k * x), (t, 1)]\n")
        lemmas = theorem("lemma", "lasts(fades, always=[], never_falls=[exp(k * t) * x >= c])") + "\n\n" + theorem(
            "at_first", "show(exp(k * t) * x >= c, using=[k * t == 0, exp(k * t) == 1])",
            "x == c, t == 0, example=[x == 1, c == 1, t == 0, k == 1]") + "\n\n"
        goal = "joined([{}], fades, start=[x == c, t == 0], always=[x > 0]{})"
        pinned = check(head + theorem("goal", goal.format("", ""), "c > 0, k > 0"), "physics")["statement"]
        proved = head + lemmas + theorem("goal", goal.format("at_first, lemma", ", using=[exp(k * t) > 0]"), "c > 0, k > 0")
        self.assertEqual(pinned, proof_statement(proved))


class InstanceAndLibrary(unittest.TestCase):
    """A formalization checks an instance and builds on the library (totum#274)."""

    HEAD = 'from totum import *\nmech = use("mechanics")\nm = unknown("m", "kg")\nv = unknown("v", "m/s")\n'
    CASE = '@theorem(example=[m == quantity("2 kg"), v == quantity("3 m/s")])'

    def program(self, decorator, goal="mech.work(m, v) > 0", given="m > 0, v > 0"):
        return (self.HEAD + f'{decorator}\ndef grows():\n    """Work is positive."""\n'
                f"    with given({given}):\n        return show({goal})\n")

    def test_an_instance_that_checks_the_goal_is_accepted_and_the_starter_runs(self):
        result = accept(self.program(self.CASE), "physics")
        self.assertEqual(result["library"], ["mechanics.work"])
        self.assertEqual(result["instance"], ["show: the theorem example meets the assumptions and the goal"])
        run = run_starter(result["starter"])
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("Prove the formal goal", run.stdout)

    def test_a_law_in_the_decorator_example_does_not_add_a_note(self):
        program = """from totum import *
mech = use("mechanics")
a = unknown("a")
x = unknown("x")
@theorem(example=[
    x == 1 + 0 * (mech.kinetic_energy(quantity("1 kg"), quantity("1 m/s") * sin(a)) / quantity("1 J")),
])
def positive():
    with given(x > 0):
        return show(mech.momentum(1, x) > 0)
"""
        result = accept(program, "physics")
        self.assertNotIn("write out the formula", result["starter"])
        self.assertIn('with stated("Prove the formal goal."):', result["starter"])
        run = run_starter(result["starter"])
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_a_goal_with_no_instance_is_refused(self):
        with self.assertRaisesRegex(Invalid, r"one exact instance, as @theorem\(example="):
            accept(self.program("@theorem"), "physics")

    def test_an_instance_at_which_the_goal_is_false_is_refused(self):
        with self.assertRaisesRegex(Invalid, "counterexample to the goal"):
            accept(self.program(self.CASE, goal="mech.work(m, v) < 0"), "physics")

    def test_an_instance_that_breaks_an_assumption_is_refused(self):
        broken = '@theorem(example=[m == quantity("-2 kg"), v == quantity("3 m/s")])'
        with self.assertRaisesRegex(Invalid, "does not meet every assumption in given"):
            accept(self.program(broken), "physics")

    def test_a_goal_on_inline_formulas_is_refused_with_the_laws_of_its_topic(self):
        program = ('from totum import *\nx = unknown("x", "m")\n@theorem(example=[x == quantity("2 m")])\n'
                   "def bigger():\n    with given(x > 0):\n        return show(x * 2 > x)\n")
        with self.assertRaisesRegex(Invalid, "kinetics.rate, kinetics.half_life_second_order"):
            accept(program, "chemistry")

    def test_library_calls_used_only_by_examples_do_not_count(self):
        head = 'from totum import *\nmech = use("mechanics")\nx = unknown("x")\ncase = mech.work(2, 3)\n'
        programs = (
            '@theorem(example=[x == case])\ndef positive():\n    return show(x*x >= 0)\n',
            '@theorem\ndef moving():\n    return joined([], [(x, 1)], start=[x > 0], '
            'always=[x > 0], example=[x == case])\n',
        )
        for body in programs:
            with self.subTest(body=body), self.assertRaisesRegex(Invalid, "Build the goal on a law"):
                accept(head + body, "physics")

    def test_stated_is_reserved_for_the_starter(self):
        program = self.program(self.CASE)
        for source in (
            program.replace("m = unknown", "stated = unknown").replace("m ==", "stated ==")
                   .replace("m > 0", "stated > 0").replace("work(m,", "work(stated,"),
            program.replace("def grows", "def stated"),
            program.replace("        return", "        stated = mech.work(m, v)\n        return"),
        ):
            with self.subTest(source=source), self.assertRaises(Invalid):
                accept(source, "physics")

    def test_starter_wraps_only_the_return_in_a_tab_indented_suite(self):
        program = self.program(self.CASE).replace(
            "        return show(mech.work(m, v) > 0)",
            "        work = mech.work(m, v); return show(\n            work > 0)  # The goal.",
        )
        program = "\n".join(line.replace("    ", "\t", len(line) - len(line.lstrip()))
                            for line in program.splitlines())
        result = accept(program, "physics")
        self.assertIn('\t\twork = mech.work(m, v)\n', result["starter"])
        self.assertIn('\t\t    return show(', result["starter"])
        self.assertIn('# The goal.', result["starter"])
        run = run_starter(result["starter"])
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_a_motion_with_no_example_start_is_refused(self):
        program = ('from totum import *\nx = unknown("x", "m")\nv = unknown("v", "m/s")\n'
                   "@theorem\ndef keeps_going():\n    return joined([], [(x, v), (v, 0)], start=[x == 0, v > 0], "
                   "always=[v > 0])\n")
        with self.assertRaisesRegex(Invalid, r"Give joined an example start"):
            accept(program, "physics")

    def test_every_law_named_in_a_refusal_is_enabled(self):
        for topic, laws in TOPIC_LAWS.items():
            for law in laws:
                with self.subTest(topic=topic, law=law):
                    program, name = law.split(".")
                    self.assertIn(name, LIBRARY[program])

    def test_the_theorem_decorator_takes_only_an_example(self):
        for decorator in ("@theorem(1)", "@theorem(example=[])", "@theorem(example=m)", "@theorem(name=3)"):
            with self.subTest(decorator), self.assertRaises(Invalid):
                check(self.program(decorator), "physics")


class CalledLaws(unittest.TestCase):
    """A goal runs only the part of the library that its laws rest on: whole, most programs take 14 s to 5 minutes."""

    RATE = ('from totum import *\nkin = use("kinetics")\nk = unknown("k", "s^-1")\na = unknown("a", "mol L^-1")\n'
            '@theorem(example=[k == quantity("2 s^-1"), a == quantity("3 mol L^-1")])\ndef goal():\n'
            '    with given(k > 0, a > 0):\n        return show(kin.rate(k, [a], [1]) > 0)\n')

    def test_every_law_a_goal_may_call_can_be_cut(self):
        # A pin whose library is written in a new way shows here. two_body_period is tried against its own simulation
        # (it is a reduction), which takes 9 s, so it is left out.
        for program, functions in formalize.LIBRARY.items():
            laws = ((program, tuple(sorted(functions - {"two_body_period"}))),)
            with self.subTest(program):
                parts = formalize.cut_programs(laws)
                public = parts[library._resolve_use(program, None)].public
                self.assertEqual([f for f in laws[0][1] if not callable(getattr(public, f, None))], [])

    def test_a_cut_library_states_the_same_goal_as_the_whole_one(self):
        head = "from totum import *\n"
        goals = [
            ('m = use("mechanics")\nx = unknown("x", "kg")\nv = unknown("v", "m/s")\n', "x > 0, v > 0, v < quantity('1000 m/s')", "m.kinetic_energy(x, v) > 0"),
            ('c = use("circuits")\nx = unknown("x", "ohm")\nv = unknown("v", "ohm")\n', "x > 0, v > 0", "c.in_parallel(x, v) < x"),
            ('e = use("electrostatics")\nx = unknown("x", "C")\nv = unknown("v", "m")\n', "x > 0, v > 0", "e.force_exact(x, x, v) > 0"),
            ('n = use("matter")\nx = unknown("x", "mol")\nv = unknown("v", "mol")\n', "x > 0, v > x", "n.particles(v) > n.particles(x)"),
        ]
        for definitions, given, claim in goals:
            with self.subTest(claim):
                program = f"{head}{definitions}@theorem\ndef goal():\n    with given({given}):\n        return show({claim})\n"
                self.assertTrue(formalize.cut_programs(formalize.called_laws(program)))
                # With nothing loaded before, or a program that another test ran whole would be used both times.
                with formalize.only_these({}), unittest.mock.patch.object(formalize, "cut_programs", wraps=formalize.cut_programs) as used:
                    cut = formalize.check(program, "physics")
                used.assert_called_once()
                with formalize.only_these({}), unittest.mock.patch.object(formalize, "cut_programs", return_value={}):
                    self.assertEqual(formalize.check(program, "physics"), cut)

    def test_a_program_that_cannot_be_cut_runs_whole(self):
        program = ('from totum import *\ns = use("mechanics")\nx = unknown("x", "kg")\nv = unknown("v", "m/s")\n@theorem\n'
                   "def goal():\n    with given(x > 0, v > 0):\n        return show(s.momentum(x, v) > 0)\n")
        formalize.cut_programs.cache_clear()
        with unittest.mock.patch.object(formalize, "Program", side_effect=formalize.NotCut("written in a new way")):
            self.assertEqual(formalize.cut_programs(formalize.called_laws(program)), {})
            self.assertEqual(formalize.check(program, "physics")["library"], ["mechanics.momentum"])
        formalize.cut_programs.cache_clear()

    def test_totum_does_not_keep_the_cut_programs(self):
        # `use` elsewhere in the same process has to find the whole library, never a part.
        with formalize.only_these({}):
            formalize.check(self.RATE, "chemistry")
            self.assertEqual(library._checked, {})

    def test_a_goal_on_a_slow_program_fits_the_time_limit(self):
        # Whole, kinetics takes minutes, and the site gives a check 15 s. In a process of its own, as there.
        with tempfile.TemporaryDirectory() as folder:
            job = Path(folder, "job.json")
            job.write_text(json.dumps({"lease": "l", "program": self.RATE, "topic": "chemistry"}), encoding="utf-8")
            done = subprocess.run([sys.executable, str(Path(formalize.__file__)), str(job), "-"], capture_output=True, text=True, timeout=15)
        self.assertEqual(json.loads(done.stdout)["library"], ["kinetics.rate"], done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
