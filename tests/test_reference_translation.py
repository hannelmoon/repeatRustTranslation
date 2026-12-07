import unittest

from repeat_writer import RustWriter


def path(name):
    return {
        "kind": {
            "serde_tag": "Path",
            "path": {"segments": [{"ident": {"name": name}}]},
        }
    }


def borrow(expression, mutable):
    return {
        "kind": {
            "serde_tag": "AddrOf",
            "mutbl": "Mut" if mutable else "Not",
            "expr": expression,
        }
    }


def dereference(expression):
    return {
        "kind": {
            "serde_tag": "Unary",
            "op": "Deref",
            "expr": expression,
        }
    }


class ReferenceCallArgumentTests(unittest.TestCase):
    def setUp(self):
        self.writer = RustWriter()

    def test_shared_borrow_is_passed_as_a_value(self):
        self.assertEqual(self.writer.call_arg(borrow(path("x"), mutable=False)), "x")

    def test_mutable_borrow_is_passed_by_reference(self):
        self.assertEqual(
            self.writer.call_arg(borrow(path("x"), mutable=True)),
            "ref x",
        )

    def test_nested_direct_mutable_borrow_uses_the_underlying_place(self):
        value = borrow(borrow(path("x"), mutable=True), mutable=True)

        self.assertEqual(self.writer.call_arg(value), "ref x")

    def test_stored_reference_value_passes_its_captures_by_reference(self):
        self.writer.accumulators["z"] = ("i32", {"x"})

        self.assertEqual(self.writer.call_arg(path("z")), "z(ref x)")

    def test_dereferenced_stored_reference_passes_the_value(self):
        self.writer.accumulators["z"] = ("i32", {"x"})

        self.assertEqual(self.writer.call_arg(dereference(path("z"))), "z(x)")


if __name__ == "__main__":
    unittest.main()
