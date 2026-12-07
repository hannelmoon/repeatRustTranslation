import json
import re
import unittest
from pathlib import Path

from repeat_writer import RustWriter


ROOT = Path(__file__).resolve().parents[1]


def render_fixture(name: str) -> str:
    with (ROOT / name).open(encoding="utf-8") as source:
        return RustWriter().crate(json.load(source))


class GeneratedOutputTests(unittest.TestCase):
    def test_repeated_reference_assignments_capture_the_current_expression(self):
        output = render_fixture("reference_bindings_clean.json")

        self.assertIn("z = accfn|e1, e2, e3| e1", output)
        self.assertIn("z = accfn|e1, e2, e3| e2", output)
        self.assertIn("z = accfn|e1, e2, e3| e3", output)
        self.assertIn("z(e1, e2, e3) = 4", output)
        self.assertNotIn("accfn|e| e1", output)

    def test_mutable_declarations_use_the_same_colon_syntax_as_other_declarations(self):
        output = render_fixture("reference_calls_clean.json")

        self.assertIn("mutable_x: T = 2", output)
        self.assertIn("z_value: T = 3", output)
        self.assertNotRegex(output, r"(?m)^\s+[A-Za-z_][A-Za-z_0-9]* T(?: =|$)")

    def test_stored_reference_calls_use_access_function_application(self):
        output = render_fixture("reference_calls_clean.json")

        self.assertIn("call take_mut(ref mutable_x)", output)
        self.assertIn("call take_mut(z(ref z_value))", output)
        self.assertNotIn("call take_mut(ref z)", output)
        self.assertIn("call take_value(z(z_value))", output)

    def test_returned_mutable_reference_uses_a_result_access_function(self):
        output = render_fixture("translation_test_clean.json")

        self.assertIn("fn increment(\\result: AccFn(i32) -> i32, value: i32, amount: i32)", output)
        self.assertIn("\\result = accfn|value| value", output)
        self.assertIn("call increment(ref \\resz_result, z(), 3)", output)

    @unittest.expectedFailure
    def test_nested_reference_parameter_is_not_flattened_to_a_value(self):
        output = render_fixture("reference_calls_clean.json")
        match = re.search(
            r"fn take_nested\((?P<signature>[^)]*)\) \{(?P<body>.*?)\n\}",
            output,
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        self.assertRegex(match.group("signature"), r"AccFn")


if __name__ == "__main__":
    unittest.main()
