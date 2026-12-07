import unittest

from preprocessor import Preprocessor, RustSyntax


class RustSyntaxTests(unittest.TestCase):
    def setUp(self):
        self.syntax = RustSyntax()

    def test_raw_string_and_comment_content_are_preserved(self):
        source = 'let text = r#"a; // still part of the string"#; // comment\n'

        rendered = self.syntax.render(self.syntax.parse_fragment(source))

        self.assertEqual(rendered, 'let text = r#"a; // still part of the string"#;')

    def test_mismatched_delimiter_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unexpected closing delimiter"):
            self.syntax.parse_fragment("fn example(]")


class PreprocessorTests(unittest.TestCase):
    def setUp(self):
        self.syntax = RustSyntax()

    def preprocess(self, source):
        parsed = self.syntax.parse_fragment(source)
        return self.syntax.render(Preprocessor().process(parsed))

    def test_compound_assignment_becomes_binary_assignment(self):
        rendered = self.preprocess("fn bump() { let mut n = 0; n += 1; }")

        self.assertIn("n = n + 1;", rendered)

    def test_if_without_else_gets_an_empty_else_branch(self):
        rendered = self.preprocess(
            "fn check(flag: bool) { if flag { work(); } }"
        )

        self.assertRegex(rendered, r"if flag\s*\{work\(\);\}\s*else\s*\{\}")

    def test_continue_targets_the_loop_inner_block(self):
        rendered = self.preprocess("fn repeat() { loop { continue; } }")

        self.assertIn("'l1: loop", rendered)
        self.assertIn("'l2:", rendered)
        self.assertIn("break 'l2", rendered)


if __name__ == "__main__":
    unittest.main()
