"""HIR inspection and rendering helpers shared by the RepeatRust writer."""

from __future__ import annotations

import re
from typing import Any

from context import TranslationContext


def tag(value: Any) -> str:
    return value.get("serde_tag", "") if isinstance(value, dict) else ""


def fail(kind: str, value: Any) -> ValueError:
    keys = ", ".join(value.keys()) if isinstance(value, dict) else type(value).__name__
    return ValueError(
        f"unsupported HIR node {kind!r}; cannot safely reconstruct it (keys: {keys})"
    )


class HIRUtils:
    """Names, paths, types, patterns, and capture analysis."""

    def __init__(self, context: TranslationContext, expression_renderer: Any) -> None:
        self.context = context
        self.expression_renderer = expression_renderer

    def expr(self, value: dict[str, Any]) -> str:
        return self.expression_renderer(value)

    def fresh(self, stem: str) -> str:
        number = self.context.counters.get(stem, 0) + 1
        self.context.counters[stem] = number
        return f"\\{stem}{number}"

    def local_capture_names(self, value: Any) -> list[str]:
        names = self.referenced_names(value) - self.bound_names(value)
        function_names = set(self.context.functions)
        return sorted(name for name in names if name not in function_names)

    def bound_names(self, value: Any) -> set[str]:
        names: set[str] = set()
        if isinstance(value, dict):
            kind = value.get("kind", value)
            if isinstance(kind, dict) and tag(kind) == "Binding":
                ident = kind.get("ident", {})
                if ident.get("name"):
                    names.add(ident["name"])
            for key, child in value.items():
                if key not in {"span", "hir_id", "owner_id", "def_id", "local_id", "res", "types", "adts"}:
                    names.update(self.bound_names(child))
        elif isinstance(value, list):
            for child in value:
                names.update(self.bound_names(child))
        return names

    def helper_params(self, captures: list[str], extras: list[str] | None = None) -> str:
        return ", ".join(list(captures) + list(extras or []))

    def call_arguments(self, captures: list[str], extras: list[str] | None = None) -> str:
        return ", ".join(f"ref {name}" for name in list(captures) + list(extras or []))

    def helper_variables(self, lines: list[str], names: list[str]) -> list[str]:
        found = re.findall(r"\\[A-Za-z_][A-Za-z_0-9]*", "\n".join(lines))
        values = list(names)
        for value in found:
            if (
                value not in self.context.helper_names
                and value not in self.context.temporary_results
                and value not in values
            ):
                values.append(value)
        return values

    def name(self, ident: dict[str, Any]) -> str:
        return ident["name"]

    def label_name(self, ident: dict[str, Any]) -> str:
        name = self.name(ident)
        return name if name.startswith("'") else "'" + name

    def path(self, value: dict[str, Any]) -> str:
        # HIR paths have a few wrappers around the actual segments.
        p = value.get("path", value)
        if tag(p) == "Resolved":
            p = p["path"]
        if tag(p) == "LangItem":
            return p.get("item", "_")
        if tag(p) == "TypeRelative":
            base = self.path(p.get("ty", {}))
            segment = p.get("seg", {}).get("ident", {}).get("name", "_")
            return f"{base}::{segment}"
        if "kind" in p and isinstance(p["kind"], dict):
            return self.path(p["kind"])
        segments = p.get("segments", [])
        if not segments:
            raise fail("Path", value)
        rendered = []
        for segment in segments:
            text = self.name(segment["ident"])
            args = segment.get("args") or {}
            values = args.get("args", []) if isinstance(args, dict) else []
            if values:
                text += "<" + ", ".join(self.generic_arg(arg) for arg in values) + ">"
            rendered.append(text)
        return "::".join(rendered)

    def generic_arg(self, value: dict[str, Any]) -> str:
        kind = value.get("kind", value)
        if tag(kind) == "Type":
            return self.ty(kind.get("ty"))
        if tag(kind) == "Const":
            return self.expr(kind.get("const", kind))
        return "_"

    def ty(self, value: dict[str, Any] | None) -> str:
        if value is None:
            return "_"
        kind = value.get("kind", value)
        t = tag(kind)
        if t in ("Int", "Uint", "Float"):
            return kind.get("ty", "_").lower()
        if t == "Bool":
            return "bool"
        if t == "Slice":
            return "[" + self.ty(kind.get("ty")) + "]"
        if t == "Array":
            return "[" + self.ty(kind.get("ty")) + "; _]"
        if t == "Never":
            return "!"
        if t == "Adt":
            return "_"
        if t == "Ref" and "mut" in kind:
            return ("&mut " if kind["mut"] else "&") + self.ty(kind.get("ty"))
        if not t and "ty" in kind and "mutbl" in kind:
            return self.ty(kind["ty"])
        if t == "Path":
            return self.path(kind)
        if t == "Ref":
            mutable = self.is_mutable_reference(value)
            lifetime = kind.get("lifetime")
            lifetime_text = lifetime.get("name", "") + " " if isinstance(lifetime, dict) and lifetime.get("name") else ""
            return "&" + lifetime_text + ("mut " if mutable else "") + self.ty(kind.get("ty"))
        if t in ("Tuple", "Tup"):
            values = kind.get("tys", kind.get("types", []))
            return "(" + ", ".join(self.ty(x) for x in values) + ("," if len(values) == 1 else "") + ")"
        raise fail(t or "type", kind)

    def function_type(self, value: dict[str, Any] | None) -> str:
        if value is not None and tag(value.get("kind", value)) == "Ref":
            return self.ty(self.reference_base(value))
        return self.ty(value)

    def is_mutable_reference(self, value: dict[str, Any]) -> bool:
        kind = value.get("kind", value)
        mutability = kind.get("mutbl", kind.get("mutability", kind.get("mut"))) if isinstance(kind, dict) else None
        if mutability is None and isinstance(kind, dict) and isinstance(kind.get("ty"), dict):
            mutability = kind["ty"].get("mutbl")
        return mutability in ("Mut", "Mutable", True) or tag(mutability) == "Mut"

    def reference_inner(self, value: dict[str, Any]) -> dict[str, Any]:
        kind = value.get("kind", value)
        inner = kind.get("ty", value)
        if isinstance(inner, dict) and not tag(inner) and "mutbl" in inner:
            return inner.get("ty", inner)
        return inner

    def reference_depth(self, value: dict[str, Any]) -> int:
        kind = value.get("kind", value)
        if tag(kind) != "Ref":
            return 0
        return 1 + self.reference_depth(self.reference_inner(value))

    def reference_base(self, value: dict[str, Any]) -> dict[str, Any]:
        while tag(value.get("kind", value)) == "Ref":
            value = self.reference_inner(value)
        return value

    def referenced_names(self, value: Any) -> set[str]:
        names: set[str] = set()
        if isinstance(value, dict):
            kind = value.get("kind", value)
            if isinstance(kind, dict) and tag(kind) == "Path":
                try:
                    path_value = kind.get("path", {})
                    resolved = path_value.get("path", path_value) if tag(path_value) == "Resolved" else path_value
                    resolution = resolved.get("res", {}) if isinstance(resolved, dict) else {}
                    path = self.path(path_value)
                    if tag(resolution) == "Local" and "::" not in path and path not in {"true", "false"}:
                        names.add(path)
                except (KeyError, ValueError):
                    pass
            ignored = {"span", "hir_id", "owner_id", "def_id", "local_def_id", "local_id", "vis_span", "ty_span", "parent", "types", "adts", "generics", "sig", "res", "ident", "name"}
            for key, child in value.items():
                if key not in ignored:
                    names.update(self.referenced_names(child))
        elif isinstance(value, list):
            for child in value:
                names.update(self.referenced_names(child))
        return names

    def pat(self, value: dict[str, Any]) -> str:
        """Print the small set of patterns used by the examples."""
        kind = value.get("kind", value)
        if tag(kind) == "Expr":
            return self.pat(kind["expr"])
        if tag(kind) == "Binding":
            prefix = "mut " if kind.get("mode", {}).get("mut") else ""
            return prefix + self.name(kind["ident"])
        if tag(kind) == "Wild":
            return "_"
        if tag(kind) == "Tuple":
            return "(" + ", ".join(self.pat(p) for p in kind.get("pats", [])) + ")"
        if tag(kind) in {"Struct", "TupleStruct"}:
            return "_"
        if tag(kind) == "Lit":
            return self.expr({"kind": kind})
        if tag(kind) == "Path":
            return self.path(kind["path"])
        if tag(kind) == "Or":
            return " | ".join(self.pat(p) for p in kind.get("pats", []))
        raise fail(tag(kind) or "pattern", kind)
