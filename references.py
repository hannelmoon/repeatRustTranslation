"""Reference, accumulator, assignment, and call-argument lowering."""

from __future__ import annotations

from typing import Any

from context import TranslationContext
from hir_utils import HIRUtils, tag


class ReferenceTranslator:
    """Apply the reference/move rules before expressions reach the writer."""

    def __init__(self, context: TranslationContext, hir: HIRUtils, expression_renderer: Any) -> None:
        self.context = context
        self.hir = hir
        self.expression_renderer = expression_renderer

    @property
    def mutable_bindings(self) -> set[str]:
        return self.context.mutable_bindings

    @property
    def binding_types(self) -> dict[str, str]:
        return self.context.binding_types

    @property
    def accumulators(self) -> dict[str, tuple[str, set[str]]]:
        return self.context.accumulators

    @property
    def nested_accumulators(self) -> dict[str, dict[str, Any]]:
        return self.context.nested_accumulators

    @property
    def nested_seen(self) -> dict[str, int]:
        return self.context.nested_seen

    def expr(self, value: dict[str, Any]) -> str:
        return self.expression_renderer(value)

    def name(self, ident: dict[str, Any]) -> str:
        return self.hir.name(ident)

    def path(self, value: dict[str, Any]) -> str:
        return self.hir.path(value)

    def ty(self, value: dict[str, Any] | None) -> str:
        return self.hir.ty(value)

    def is_mutable_reference(self, value: dict[str, Any]) -> bool:
        return self.hir.is_mutable_reference(value)

    def reference_inner(self, value: dict[str, Any]) -> dict[str, Any]:
        return self.hir.reference_inner(value)

    def reference_base(self, value: dict[str, Any]) -> dict[str, Any]:
        return self.hir.reference_base(value)

    def reference_depth(self, value: dict[str, Any]) -> int:
        return self.hir.reference_depth(value)

    def referenced_names(self, value: Any) -> set[str]:
        return self.hir.referenced_names(value)

    def prepare_accumulators(self, statements: list[dict[str, Any]]) -> None:
        declarations: dict[str, str] = {}
        nested_declarations: dict[str, str] = {}
        for statement in statements:
            kind = statement.get("kind", {})
            if tag(kind) != "Let":
                continue
            let = kind["let"]
            pattern = let.get("pat", {}).get("kind", {})
            ty = let.get("ty")
            if pattern.get("mode", {}).get("mut") and ty is not None:
                value_type = self.reference_inner(ty) if tag(ty.get("kind", ty)) == "Ref" else ty
                name = self.name(pattern["ident"])
                self.mutable_bindings.add(name)
                self.binding_types.setdefault(name, self.ty(value_type))
            if pattern.get("mode", {}).get("mut") and ty is not None and tag(ty.get("kind", ty)) == "Ref" and self.is_mutable_reference(ty) and let.get("init") is None:
                name = self.name(pattern["ident"])
                if self.reference_depth(ty) >= 2:
                    nested_declarations[name] = self.ty(self.reference_base(ty))
                else:
                    declarations[name] = self.ty(self.reference_inner(ty))

        for name, value_type in declarations.items():
            # Register the declarations before scanning assignments.  The
            # assignment predicate uses this table to recognize writes to a
            # stored reference; delaying registration makes the first
            # function that declares a reference miss all of its captures.
            self.accumulators[name] = (value_type, set())
            captures: set[str] = set()
            for statement in statements:
                kind = statement.get("kind", {})
                if tag(kind) != "Semi" or not self._is_accumulator_assignment(kind.get("expr"), name):
                    continue
                rhs = kind["expr"]["kind"]["right"]["kind"].get("expr")
                captures.update(self.referenced_names(rhs) & self.mutable_bindings)
            self.accumulators[name] = (value_type, captures)

        for name, base in nested_declarations.items():
            self.nested_accumulators[name] = {"base": base, "captures": set(), "count": 0}
            captures: set[str] = set()
            count = 0
            for statement in statements:
                kind = statement.get("kind", {})
                if tag(kind) != "Semi" or not self._is_accumulator_assignment(kind.get("expr"), name):
                    continue
                rhs = kind["expr"]["kind"].get("right", {})
                for _ in range(2):
                    if tag(rhs.get("kind", {})) != "AddrOf":
                        break
                    rhs = rhs["kind"].get("expr", {})
                captures.update(self.referenced_names(rhs) & self.mutable_bindings)
                count += 1
            self.nested_accumulators[name] = {"base": base, "captures": captures, "count": count}
            self.nested_seen[name] = 0

    def _is_accumulator_assignment(self, value: dict[str, Any] | None, name: str | None = None) -> bool:
        if not isinstance(value, dict):
            return False
        kind = value.get("kind", value)
        if tag(kind) != "Assign":
            return False
        try:
            left_name = self.assignment_name(kind["left"])
        except (KeyError, ValueError):
            return False
        if left_name not in self.accumulators and left_name not in self.nested_accumulators:
            return False
        if name is not None and left_name != name:
            return False
        right = kind.get("right", {}).get("kind", {})
        return tag(right) != "AddrOf" or self.is_mutable_reference(right)

    def assignment_name(self, value: dict[str, Any]) -> str:
        kind = value.get("kind", value)
        if tag(kind) == "Path":
            return self.path(kind["path"])
        if tag(kind) == "Unary" and kind.get("op") == "Deref":
            return self.assignment_name(kind["expr"])
        raise ValueError("unsupported assignment target")

    def call_arg(self, value: dict[str, Any], expected_type: dict[str, Any] | None = None) -> str:
        """Turn Rust borrowing syntax into RepeatRust call arguments."""
        kind = value.get("kind", value)
        t = tag(kind)
        if t == "AddrOf":
            inner = kind.get("expr", {})
            if self.deref_depth(inner) == 0 and tag(inner.get("kind", {})) == "AddrOf":
                inner = inner["kind"].get("expr", {})
            return ("ref " if self.is_mutable_reference(kind) else "") + self.expr(inner)
        if t == "Path":
            name = self.path(kind["path"])
            if name in self.accumulators:
                captures = sorted(self.accumulators[name][1])
                return f"{name}({', '.join(f'ref {v}' for v in captures)})"
            if name in self.nested_accumulators:
                spec = self.nested_accumulators[name]
                fresh = ", ".join(f"\\{name}{i}" for i in range(1, spec["count"] + 1))
                inner = spec.get("inner_refs", [])
                refs = ", ".join(f"ref {v}" for v in (inner or sorted(spec["captures"])))
                return f"{name}({fresh})({refs})"
            return self.expr(value)
        if t == "Unary" and kind.get("op") == "Deref":
            name = self.assignment_name(kind.get("expr", {}))
            depth = self.deref_depth(value)
            if name in self.accumulators:
                return f"{name}({', '.join(sorted(self.accumulators[name][1]))})"
            if name in self.nested_accumulators:
                spec = self.nested_accumulators[name]
                fresh = ", ".join(f"\\{name}{i}" for i in range(1, spec["count"] + 1))
                arguments = sorted(spec["captures"])
                if depth < 2:
                    arguments = [f"ref {v}" for v in arguments]
                return f"{name}({fresh})({', '.join(arguments)})"
            return self.expr(kind.get("expr", {}))
        return self.expr(value)

    def deref_depth(self, value: dict[str, Any]) -> int:
        kind = value.get("kind", value)
        if tag(kind) == "Unary" and kind.get("op") == "Deref":
            return 1 + self.deref_depth(kind["expr"])
        return 0
