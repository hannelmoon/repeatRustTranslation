import unittest

from translation import Translation


class TranslationCompositionTests(unittest.TestCase):
    def test_then_preserves_order_for_statements_and_declarations(self):
        first = Translation(
            statements=["first();"],
            declarations=["fn first_helper() {}"],
            value="first_value",
        )
        second = Translation(
            statements=["second();"],
            declarations=["fn second_helper() {}"],
            value="second_value",
        )

        result = first.then(second)

        self.assertEqual(result.statements, ["first();", "second();"])
        self.assertEqual(
            result.declarations,
            ["fn first_helper() {}", "fn second_helper() {}"],
        )
        self.assertEqual(result.value, "second_value")

    def test_statement_splits_multiline_output_and_preserves_blank_lines(self):
        result = Translation.statement("one();\n\n two();")

        self.assertEqual(result.statements, ["one();", "", " two();"])


if __name__ == "__main__":
    unittest.main()
