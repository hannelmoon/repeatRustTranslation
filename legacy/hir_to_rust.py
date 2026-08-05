#!/usr/bin/env python3
"""Reconstruct readable Rust from a JSON file emitted by key-rustc-wrapper.

This is intentionally a source generator, not a lossless HIR deserializer:
compiler IDs, spans, and resolution data are metadata and are not emitted.
The generator currently covers the HIR forms used by simple.json and gives a
useful error when it encounters a form that has not been implemented yet.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


class UnsupportedHIR(ValueError):
    pass


BINOPS = {
    "Add": "+", "Sub": "-", "Mul": "*", "Div": "/", "Rem": "%",
    "And": "&&", "Or": "||", "BitXor": "^", "BitAnd": "&",
    "BitOr": "|", "Shl": "<<", "Shr": ">>", "Eq": "==", "Lt": "<",
    "Le": "<=", "Ne": "!=", "Ge": ">=", "Gt": ">",
}


def tag(value: Any) -> str:
    return value.get("serde_tag", "") if isinstance(value, dict) else ""


def fail(kind: str, value: Any) -> UnsupportedHIR:
    return UnsupportedHIR(
        f"unsupported HIR node {kind!r}; cannot safely reconstruct it "
        f"(keys: {', '.join(value.keys()) if isinstance(value, dict) else type(value).__name__})"
    )


class RustWriter:
    def __init__(self, indent: str = "    ", repeat_language: bool = True) -> None:
        self.indent = indent
        self.repeat_language = repeat_language
        self.mutable_bindings: set[str] = set()
        self.binding_types: dict[str, str] = {}
        self.accumulators: dict[str, tuple[str, set[str]]] = {}
        self.nested_accumulators: dict[str, dict[str, Any]] = {}
        self.nested_seen: dict[str, int] = {}
        self.type_map: dict[tuple[int, int], dict[str, Any]] = {}
        self.functions: dict[str, dict[str, Any]] = {}
        # Control-flow lowering state.  These names deliberately live in one
        # monotonically increasing namespace: helpers created while lowering
        # nested expressions must never reuse a previous `\resi`, `\loopi`,
        # or condition variable.
        self.counters: dict[str, int] = {}
        self.helpers: list[str] = []
        self.control_stack: list[dict[str, Any]] = []
        self.current_function: str | None = None

    def fresh(self, stem: str) -> str:
        """Return a stable, monotonically numbered repeat-language name."""
        number = self.counters.get(stem, 0) + 1
        self.counters[stem] = number
        return f"\\{stem}{number}"

    def tr1(self, value: dict[str, Any], level: int = 0) -> str:
        """Translate a node's statement part.

        Keeping this as a named operation is useful because helper bodies and
        ordinary function bodies use exactly the same lowering rules.
        """
        if tag(value.get("kind", value)) in {"Semi", "Let", "Item", "Expr"}:
            return self.stmt(value, level)
        return self.expr_statement(value, level)

    def tr2(self, value: dict[str, Any]) -> None:
        """Collect declaration parts generated while translating `value`.

        Helpers are appended as soon as they are discovered, but this method
        gives the recursive translation an explicit second phase and is the
        place to extend when declarations need deferred ordering.
        """
        kind = value.get("kind", value)
        if tag(kind) in {"If", "Loop", "Block", "Binary", "Match"}:
            # The corresponding tr1 operation has already registered the
            # helper declaration.  Nested nodes are translated by that
            # operation, so there is no duplicate walk here.
            return

    def local_capture_names(self, value: Any) -> list[str]:
        names = self.referenced_names(value) - self.bound_names(value)
        function_names = set(self.functions)
        return sorted(name for name in names if name not in function_names)

    def bound_names(self, value: Any) -> set[str]:
        """Names introduced inside a helper body, rather than captured."""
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
        values = list(captures) + list(extras or [])
        return ", ".join(values)

    def call_refs(self, captures: list[str]) -> str:
        return ", ".join(f"ref {name}" for name in captures)

    def call_arguments(self, captures: list[str], extras: list[str] | None = None) -> str:
        return ", ".join(f"ref {name}" for name in list(captures) + list(extras or []))

    def name(self, ident: dict[str, Any]) -> str:
        return ident["name"]

    def label_name(self, ident: dict[str, Any]) -> str:
        name = self.name(ident)
        return name if name.startswith("'") else "'" + name

    def path(self, value: dict[str, Any]) -> str:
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
            # Compiler-inferred local types carry a structural ADT record but
            # not a printable source path in this HIR export.  Repeat output
            # does not require the inferred type for implicit bindings.
            return "_"
        if t == "Ref" and "mut" in kind:
            return ("&mut " if kind["mut"] else "&") + self.ty(kind.get("ty"))
        # rustc represents the payload of a reference type as MutTy
        # (`ty` plus `mutbl`) without a serde tag.
        if not t and "ty" in kind and "mutbl" in kind:
            return self.ty(kind["ty"])
        if t == "Path":
            return self.path(kind)
        if t == "Ref":
            mutable = self.is_mutable_reference(value)
            lifetime = kind.get("lifetime")
            lifetime_text = ""
            if isinstance(lifetime, dict) and lifetime.get("name"):
                lifetime_text = lifetime["name"] + " "
            return "&" + lifetime_text + ("mut " if mutable else "") + self.ty(kind.get("ty"))
        if t in ("Tuple", "Tup"):
            values = kind.get("tys", kind.get("types", []))
            return "(" + ", ".join(self.ty(x) for x in values) + ("," if len(values) == 1 else "") + ")"
        raise fail(t or "type", kind)

    def function_type(self, value: dict[str, Any] | None) -> str:
        """Function parameters/results expose values, not Rust references."""
        if value is not None and tag(value.get("kind", value)) == "Ref":
            return self.ty(self.reference_inner(value))
        return self.ty(value)

    def is_mutable_reference(self, value: dict[str, Any]) -> bool:
        """Return whether a HIR reference type/address-of is mutable."""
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
        """Collect local variable names occurring in an expression."""
        names: set[str] = set()
        if isinstance(value, dict):
            kind = value.get("kind", value)
            if isinstance(kind, dict) and tag(kind) == "Path":
                try:
                    path_value = kind.get("path", {})
                    resolved = path_value.get("path", path_value) if tag(path_value) == "Resolved" else path_value
                    resolution = resolved.get("res", {}) if isinstance(resolved, dict) else {}
                    path = self.path(path_value)
                    is_local = tag(resolution) == "Local"
                    if is_local and "::" not in path and path not in {"true", "false"}:
                        names.add(path)
                except (KeyError, UnsupportedHIR):
                    pass
            # Do not walk compiler metadata.  A HIR node carries spans,
            # owners, types, and resolution records which can be much larger
            # than the expression itself and cannot introduce local captures.
            ignored = {
                "span", "hir_id", "owner_id", "def_id", "local_def_id",
                "local_id", "vis_span", "ty_span", "parent", "types",
                "adts", "generics", "sig", "res", "ident", "name",
            }
            for key, child in value.items():
                if key not in ignored:
                    names.update(self.referenced_names(child))
        elif isinstance(value, list):
            for child in value:
                names.update(self.referenced_names(child))
        return names

    def pat(self, value: dict[str, Any]) -> str:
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

    def expr_statement(self, value: dict[str, Any], level: int = 0) -> str:
        """Translate an expression used as a statement."""
        kind = value.get("kind", value)
        t = tag(kind)
        if t == "Break":
            return self.lower_break(kind, level)
        if t == "Continue":
            label = kind.get("dest", {}).get("label")
            label_text = self.label_name(label["ident"]) if label else ""
            # The repeat language has no distinct continue primitive in the
            # supplied rules.  Preserve it until a target-specific rule is
            # chosen; silently turning it into break changes semantics.
            return f"continue{(' ' + label_text) if label_text else ''};"
        if t == "Ret":
            return self.lower_return(kind, level)
        if t in {"If", "Loop", "Block", "Match"} or (t == "Binary" and kind.get("op", {}).get("node") in {"And", "Or"}):
            lines = self.lower_statement_control(kind, level)
            return "\n".join(lines)
        if t == "Assign":
            return self.lower_assignment(kind, level)
        return self.expr(value) + ";"

    def lower_statement_control(self, kind: dict[str, Any], level: int) -> list[str]:
        """Lower a control-flow expression whose value is discarded."""
        t = tag(kind)
        if t == "If":
            return self.lower_if(kind, None, level)
        if t == "Loop":
            return self.lower_loop(kind, None, level)
        if t == "Block":
            return self.lower_block(kind, None, level)
        if t == "Binary" and kind.get("op", {}).get("node") in {"And", "Or"}:
            temporary = self.fresh("res")
            return self.lower_short_circuit(kind, temporary, level)
        return [self.expr(kind) + ";"]

    def lower_value(self, value: dict[str, Any], level: int = 0) -> tuple[list[str], str]:
        """Lower a control-flow/value expression and return setup plus value."""
        kind = value.get("kind", value)
        t = tag(kind)
        result = self.fresh("res")
        if t == "If":
            return self.lower_if(kind, result, level), result
        if t == "Loop":
            return self.lower_loop(kind, result, level), result
        if t == "Block":
            return self.lower_block(kind, result, level), result
        if t == "Binary" and kind.get("op", {}).get("node") in {"And", "Or"}:
            return self.lower_short_circuit(kind, result, level), result
        if t == "Match":
            # `?` is represented by a compiler-generated Match.  The current
            # lowering rules do not define a separate Match helper, so retain
            # the match expression while still lowering control-flow around it.
            return [], self.expr(value)
        raise fail(t or "value", kind)

    def branch_body(self, value: dict[str, Any], result: str | None, level: int) -> list[str]:
        """Translate a branch block, assigning its final value when needed."""
        kind = value.get("kind", value)
        if tag(kind) == "Block":
            block = kind["block"]
            lines: list[str] = []
            for statement in block.get("stmts", []):
                rendered = self.tr1(statement, level)
                if rendered:
                    lines.extend(rendered.splitlines())
            final = block.get("expr")
            if final is not None:
                if result is not None:
                    setup, expression = self.render_expression(final, level)
                    lines.extend(setup)
                    lines.append(f"{result} = {expression};")
                else:
                    rendered = self.expr_statement(final, level)
                    if rendered:
                        lines.extend(rendered.splitlines())
            return lines
        if result is None:
            return [self.expr(value) + ";"]
        setup, expression = self.render_expression(value, level)
        return setup + [f"{result} = {expression};"]

    def render_expression(self, value: dict[str, Any], level: int = 0) -> tuple[list[str], str]:
        kind = value.get("kind", value)
        if tag(kind) in {"If", "Loop", "Block"} or (tag(kind) == "Binary" and kind.get("op", {}).get("node") in {"And", "Or"}):
            return self.lower_value(kind, level)
        return [], self.expr(value)

    def lower_if(self, kind: dict[str, Any], result: str | None, level: int) -> list[str]:
        condition = kind["cond"]
        then = kind["then"]
        otherwise = kind.get("els")
        captures = self.local_capture_names([condition, then, otherwise])
        cond_name = self.fresh("ifcond")
        if_name = self.fresh("if")
        else_name = self.fresh("else")
        extra = [cond_name] + ([result] if result is not None else [])

        if_lines = [f"fn {if_name}({self.helper_params(captures, extra)}) {{"]
        if_lines.append(f"{self.indent}{cond_name} = {self.expr(condition)};")
        if_lines.append(f"{self.indent}if false == {cond_name} return;")
        inherited = self.control_stack[-1].copy() if self.control_stack else {"label": None, "result": result}
        self.control_stack.append(inherited)
        body = self.branch_body(then, result, level + 1)
        self.control_stack.pop()
        if_lines.extend(self.indent + line for line in body)
        if_lines.append("}")

        else_lines = [f"fn {else_name}({self.helper_params(captures, extra)}) {{"]
        else_lines.append(f"{self.indent}if true == {cond_name} return;")
        if otherwise is not None:
            self.control_stack.append(inherited.copy())
            body = self.branch_body(otherwise, result, level + 1)
            self.control_stack.pop()
            else_lines.extend(self.indent + line for line in body)
        else_lines.append("}")
        self.helpers.extend(["\n".join(if_lines), "\n".join(else_lines)])

        refs = self.call_arguments(captures, extra)
        lines = [f"call {if_name}({refs});", f"call {else_name}({refs});", "if \\break != NO_BREAK return;"]
        return lines

    def lower_loop(self, kind: dict[str, Any], result: str | None, level: int) -> list[str]:
        block = kind["block"]
        captures = self.local_capture_names(block)
        loop_name = self.fresh("loop")
        label = kind.get("label")
        label_text = self.label_name(label["ident"]) if label else None
        extras = [result] if result is not None else []
        lines = [f"fn {loop_name}({self.helper_params(captures, extras)}) {{"]
        self.control_stack.append({"label": label_text, "result": result})
        body: list[str] = []
        for statement in block.get("stmts", []):
            rendered = self.tr1(statement, level + 1)
            if rendered:
                body.extend(rendered.splitlines())
        final = block.get("expr")
        if final is not None:
            if result is not None:
                setup, expression = self.render_expression(final, level + 1)
                body.extend(setup)
                body.append(f"{result} = {expression};")
            else:
                rendered = self.expr_statement(final, level + 1)
                if rendered:
                    body.extend(rendered.splitlines())
        self.control_stack.pop()
        lines.extend(self.indent + line for line in body)
        lines.append(f"{self.indent}repeat")
        lines.append("}")
        self.helpers.append("\n".join(lines))
        refs = self.call_arguments(captures, extras)
        return [f"call {loop_name}({refs});", "if \\break != NO_BREAK return;"]

    def lower_block(self, kind: dict[str, Any], result: str | None, level: int) -> list[str]:
        block = kind["block"]
        captures = self.local_capture_names(block)
        block_name = self.fresh("block")
        label = kind.get("label")
        label_text = self.label_name(label["ident"]) if label else None
        block_result = result or self.fresh("bres")
        lines = [f"fn {block_name}({self.helper_params(captures, [block_result])}) {{"]
        self.control_stack.append({"label": label_text, "result": block_result})
        body: list[str] = []
        for statement in block.get("stmts", []):
            rendered = self.tr1(statement, level + 1)
            if rendered:
                body.extend(rendered.splitlines())
        final = block.get("expr")
        if final is not None:
            setup, expression = self.render_expression(final, level + 1)
            body.extend(setup)
            body.append(f"{block_result} = {expression};")
        self.control_stack.pop()
        lines.extend(self.indent + line for line in body)
        lines.append("}")
        self.helpers.append("\n".join(lines))
        refs = self.call_arguments(captures, [block_result])
        guard = f" & \\break != {label_text}" if label_text else ""
        result_assignment = [f"{result} = {block_result};"] if result and result != block_result else []
        return [
            f"call {block_name}({refs});",
            f"if \\break != NO_BREAK{guard} return;",
            "\\break = NO_BREAK;",
        ] + result_assignment

    def lower_short_circuit(self, kind: dict[str, Any], result: str, level: int) -> list[str]:
        op = kind["op"]["node"]
        stem = "and" if op == "And" else "or"
        check = "false" if op == "And" else "true"
        helper_name = self.fresh(stem)
        captures = self.local_capture_names([kind["left"], kind["right"]])
        result_name = self.fresh("and_res" if op == "And" else "or_res")
        lines = [f"fn {helper_name}({self.helper_params(captures, [result_name])}) {{"]
        lines.append(f"{self.indent}{result_name} = {self.expr(kind['left'])};")
        lines.append(f"{self.indent}if {check} == {result_name} return;")
        lines.append(f"{self.indent}{result_name} = {self.expr(kind['right'])};")
        lines.append("}")
        self.helpers.append("\n".join(lines))
        refs = self.call_arguments(captures, [result_name])
        return [f"call {helper_name}({refs});", "if \\break != NO_BREAK return;", f"{result} = {result_name};"]

    def lower_break(self, kind: dict[str, Any], level: int) -> str:
        if not self.control_stack:
            return "break;"
        context = self.control_stack[-1]
        result = context.get("result")
        expression = kind.get("expr")
        lines: list[str] = []
        if expression is not None and result is not None:
            setup, rendered = self.render_expression(expression, level)
            lines.extend(setup)
            lines.append(f"{result} = {rendered};")
        label = kind.get("dest", {}).get("label")
        label_text = self.label_name(label["ident"]) if label else context.get("label")
        if label_text:
            lines.append(f"\\break = {label_text};")
        else:
            lines.append("\\break = NO_BREAK;")
        lines.append("if true return;")
        return "\n".join(lines)

    def lower_return(self, kind: dict[str, Any], level: int) -> str:
        expression = kind.get("expr")
        if not self.control_stack:
            return "return" + (" " + self.expr(expression) if expression else "") + ";"
        lines: list[str] = []
        if expression is not None:
            setup, rendered = self.render_expression(expression, level)
            lines.extend(setup)
            lines.append(f"\\result = {rendered};")
        lines.extend(["\\break = BREAK_RETURN;", "if true return;"])
        return "\n".join(lines)

    def lower_assignment(self, kind: dict[str, Any], level: int) -> str:
        left = kind["left"]
        right = kind["right"]
        right_kind = right.get("kind", right)
        if tag(right_kind) == "Call":
            callee = right_kind.get("callee", {})
            callee_kind = callee.get("kind", callee)
            if tag(callee_kind) == "Path":
                function_name = self.path(callee_kind["path"])
                function = self.functions.get(function_name)
                if function and function.get("returns_mut_ref"):
                    lhs_name = self.assignment_name(left)
                    result_name = self.fresh("res")
                    arguments = right_kind.get("args", [])
                    call_args = [f"ref {result_name}"] + [self.call_arg(a) for a in arguments]
                    captures = sorted(self.referenced_names(arguments) & self.mutable_bindings)
                    self.accumulators[lhs_name] = (function["return_type"], set(captures))
                    values = ", ".join(self.call_value_arg(a) for a in arguments)
                    capture_text = ", ".join(captures)
                    return (
                        f"call {function_name}({', '.join(call_args)});\n"
                        f"{lhs_name} = accfn|{capture_text}| {result_name}({values});"
                    )
        setup, rendered = self.render_expression(right, level)
        setup.append(f"{self.expr(left)} = {rendered};")
        return "\n".join(setup)

    def expr(self, value: dict[str, Any]) -> str:
        kind = value.get("kind", value)
        t = tag(kind)
        if t == "Expr":
            return self.expr(kind["expr"])
        if t == "Path":
            return self.path(kind["path"])
        if t == "Let":
            let = kind["let"]
            return f"let {self.pat(let['pat'])} = {self.expr(let['init'])}"
        if t in {"Break", "Continue", "Ret"}:
            return self.expr_statement(value, getattr(self, "level", 0)).replace("\n", " ")
        if t in {"If", "Loop"} or (t == "Binary" and kind.get("op", {}).get("node") in {"And", "Or"}):
            setup, result = self.lower_value(kind, getattr(self, "level", 0))
            return "{ " + " ".join(setup + [result]) + " }"
        if t == "DropTemps":
            return self.expr(kind["expr"])
        if t == "Type":
            return self.expr(kind["expr"])
        if t == "Cast":
            return f"({self.expr(kind['expr'])} as {self.ty(kind['ty'])})"
        if t == "Block":
            return self.block(kind["block"], expression=True)
        if t == "AddrOf":
            mutable = kind.get("mutbl", kind.get("mutability", kind.get("mut", "")))
            mutable = mutable in ("Mut", "Mutable", True) or tag(mutable) == "Mut"
            return "&" + ("mut " if mutable else "") + self.expr(kind["expr"])
        if t == "Tup":
            values = kind.get("exprs", [])
            return "(" + ", ".join(self.expr(x) for x in values) + ("," if len(values) == 1 else "") + ")"
        if t == "Array":
            return "[" + ", ".join(self.expr(x) for x in kind.get("exprs", [])) + "]"
        if t == "Lit":
            literal = kind.get("lit", {}).get("node", {})
            node = tag(literal)
            if node == "Str":
                return json.dumps(literal.get("symbol", ""))
            if node == "Char":
                return repr(literal.get("char", ""))
            if node == "Byte":
                return str(literal.get("byte", 0))
            if node == "ByteStr":
                return "b" + json.dumps(bytes(literal.get("bytes", [])).decode("latin1"))
            if node == "Int":
                return str(literal["value"])
            if node == "Bool":
                return str(literal.get("value", literal.get("val"))).lower()
            raise fail(f"Lit/{node}", kind)
        if t == "Call":
            return f"{self.expr(kind['callee'])}({', '.join(self.call_arg(a) for a in kind.get('args', []))})"
        if t == "MethodCall":
            method = self.name(kind["segment"]["ident"])
            args = ", ".join(self.call_arg(a) for a in kind.get("args", []))
            return f"{self.expr(kind['callee'])}.{method}({args})"
        if t == "Field":
            return f"{self.expr(kind['expr'])}.{kind['field']['name']}"
        if t == "Index":
            return f"{self.expr(kind['base'])}[{self.expr(kind['idx'])}]"
        if t == "Unary":
            if kind.get("op") == "Deref":
                return "*" + self.expr(kind["expr"])
            if kind.get("op") == "Not":
                return "!" + self.expr(kind["expr"])
            if kind.get("op") == "Neg":
                return "-" + self.expr(kind["expr"])
            raise fail(f"Unary/{kind.get('op')}", kind)
        if t == "Assign":
            return f"{self.expr(kind['left'])} = {self.expr(kind['right'])}"
        if t == "AssignOp":
            operators = {
                "AddAssign": "+=", "SubAssign": "-=", "MulAssign": "*=",
                "DivAssign": "/=", "RemAssign": "%=", "BitXorAssign": "^=",
                "BitAndAssign": "&=", "BitOrAssign": "|=", "ShlAssign": "<<=",
                "ShrAssign": ">>=",
            }
            op = kind.get("op", {}).get("node", "")
            if op not in operators:
                raise fail(f"AssignOp/{op}", kind)
            return f"{self.expr(kind['left'])} {operators[op]} {self.expr(kind['right'])}"
        if t == "Match":
            arms = []
            for arm in kind.get("arms", []):
                pattern = self.pat(arm["pat"])
                guard = arm.get("guard")
                guard_text = f" if {self.expr(guard)}" if guard else ""
                arms.append(f"{pattern}{guard_text} => {self.expr(arm['body'])}")
            return "match " + self.expr(kind["expr"]) + " { " + ", ".join(arms) + " }"
        if t == "Binary":
            op = kind.get("op", {}).get("node")
            if op not in BINOPS:
                raise fail(f"Binary/{op}", kind)
            return f"{self.expr(kind['left'])} {BINOPS[op]} {self.expr(kind['right'])}"
        raise fail(t or "expression", kind)

    def stmt(self, value: dict[str, Any], level: int) -> str:
        kind = value.get("kind", value)
        t = tag(kind)
        if t == "Semi":
            expression_kind = kind.get("expr", {}).get("kind", {})
            if tag(expression_kind) in {"Break", "Continue", "Ret", "If", "Loop", "Block", "Match"}:
                return self.expr_statement(kind["expr"], level)
            if tag(expression_kind) == "AssignOp":
                return self.expr(kind["expr"]) + ";"
            if self.repeat_language and self._is_accumulator_assignment(kind["expr"]):
                assignment = kind["expr"]["kind"]
                name = self.assignment_name(assignment["left"])
                if name in self.nested_accumulators:
                    spec = self.nested_accumulators[name]
                    index = self.nested_seen.get(name, 0) + 1
                    rhs = assignment["right"]
                    captures = ", ".join(sorted(spec["captures"]))
                    fresh = f"\\{name}{index}"
                    fresh_names = ", ".join(f"\\{name}{i}" for i in range(1, spec["count"] + 1))
                    lhs_depth = self.deref_depth(assignment["left"])

                    # *w = &mut e  ->  (\w1,...,\wk) = accfn|v...| e
                    if lhs_depth == 1 and tag(rhs.get("kind", {})) == "AddrOf":
                        self.nested_seen[name] = index
                        return f"({fresh_names}) = accfn|{captures}| {self.expr(rhs['kind']['expr'])};"

                    # **w = e  ->  w(\w1,...,\wk)(v1,...,vn) = e
                    if lhs_depth >= 2:
                        self.nested_seen[name] = index
                        return f"{name}({fresh_names})({captures}) = {self.expr(rhs)};"

                    # w = e is defined as w = &mut&mut **e.
                    if tag(rhs.get("kind", {})) != "AddrOf":
                        rhs = {"kind": {"serde_tag": "Unary", "op": "Deref", "expr": rhs}}
                        rhs = {"kind": {"serde_tag": "Unary", "op": "Deref", "expr": rhs}}
                    else:
                        for _ in range(2):
                            if tag(rhs.get("kind", {})) != "AddrOf":
                                raise UnsupportedHIR("nested accumulator assignment must use &mut&mut")
                            rhs = rhs["kind"]["expr"]
                    self.nested_seen[name] = index
                    return (
                        f"{fresh} = accfn|{captures}| {self.expr(rhs)};\n"
                        f"{name} = accfn|{fresh_names}| {fresh};"
                    )
                captures = self.accumulators[name][1]
                capture_text = ", ".join(sorted(captures))
                rhs = assignment["right"]
                if tag(assignment["left"].get("kind", {})) == "Unary":
                    return f"{name}({capture_text}) = {self.expr(rhs)};"
                if tag(rhs.get("kind", {})) == "AddrOf":
                    rhs = rhs["kind"]["expr"]
                else:
                    # z = e is defined as z = &mut *e.
                    rhs = {"kind": {"serde_tag": "Unary", "op": "Deref", "expr": rhs}}
                return f"{name} = accfn|{capture_text}| {self.expr(rhs)};"
            if self.repeat_language:
                assignment = kind.get("expr", {}).get("kind", {})
                left = assignment.get("left", {})
                if (
                    tag(assignment) == "Assign"
                    and tag(left.get("kind", {})) == "Unary"
                    and left["kind"].get("op") == "Deref"
                ):
                    # Ordinary mutable references are represented directly in
                    # the repeat language, so `*i = e` becomes `i = e`.
                    return f"{self.assignment_name(left)} = {self.expr(assignment['right'])};"
            if tag(expression_kind) == "Assign":
                return self.lower_assignment(expression_kind, level)
            if tag(kind.get("expr", {}).get("kind", {})) == "Ret":
                return self.stmt(kind["expr"], level)
            return self.expr(kind["expr"]) + ";"
        if t == "Expr":
            return self.expr_statement(kind["expr"], level)
        if t == "Ret":
            return "return" + (" " + self.expr(kind["expr"]) if kind.get("expr") else "") + ";"
        if t == "Let":
            let = kind["let"]
            pattern = let["pat"]
            name = self.pat(pattern)
            if not self.repeat_language:
                result = "let " + name
                if let.get("ty") is not None:
                    result += ": " + self.ty(let["ty"])
                if let.get("init") is not None:
                    result += " = " + self.expr(let["init"])
                return result + ";"

            # Repeat-language declarations do not use `let`.  `mut` is a
            # property of the source binding, needed below for AccFn capture.
            plain_name = name.removeprefix("mut ")
            if isinstance(pattern.get("kind"), dict) and pattern["kind"].get("mode", {}).get("mut"):
                self.mutable_bindings.add(plain_name)

            declared_type = let.get("ty")
            explicit_type = declared_type
            init = let.get("init")
            init_kind = init.get("kind", {}) if init is not None else {}
            if init is not None and (tag(init_kind) in {"If", "Loop", "Block", "Match"} or (tag(init_kind) == "Binary" and init_kind.get("op", {}).get("node") in {"And", "Or"})):
                setup, expression = self.render_expression(init, level)
                plain_name = name.removeprefix("mut ")
                if pattern.get("kind", {}).get("mode", {}).get("mut"):
                    self.mutable_bindings.add(plain_name)
                if declared_type is not None:
                    self.binding_types.setdefault(plain_name, self.ty(declared_type))
                setup.append(f"{plain_name} = {expression};")
                return "\n".join(setup)
            if declared_type is None and isinstance(init, dict):
                owner = init.get("hir_id", {}).get("owner", {}).get("def_id", {}).get("local_def_index")
                local = init.get("hir_id", {}).get("local_id")
                declared_type = self.type_map.get((owner, local))
            if self.repeat_language and isinstance(init, dict) and tag(init.get("kind", {})) == "Call":
                callee = init["kind"].get("callee", {})
                if tag(callee.get("kind", {})) == "Path":
                    function_name = self.path(callee["kind"]["path"])
                    function = self.functions.get(function_name)
                    if function and function.get("returns_mut_ref"):
                        result_name = "\\res" + plain_name
                        arguments = init["kind"].get("args", [])
                        argument_text = ", ".join(self.call_arg(argument) for argument in arguments)
                        value_argument_text = ", ".join(self.call_value_arg(argument) for argument in arguments)
                        captures = sorted(self.referenced_names(arguments) & self.mutable_bindings)
                        capture_text = ", ".join(captures)
                        self.accumulators[plain_name] = (function["return_type"], set(captures))
                        return (
                            f"call {function_name} (ref {result_name}, {argument_text});\n"
                            f"{plain_name} = accfn|{capture_text}| {result_name}({value_argument_text});"
                        )
            if (
                self.repeat_language
                and explicit_type is None
                and init is not None
                and tag(init.get("kind", {})) == "Call"
                and declared_type is not None
                and tag(declared_type.get("kind", declared_type)) == "Ref"
                and self.is_mutable_reference(declared_type)
            ):
                captures: set[str] = set()
                for argument in init["kind"].get("args", []):
                    argument_kind = argument.get("kind", {})
                    if tag(argument_kind) == "AddrOf" and self.is_mutable_reference(argument_kind):
                        target = argument_kind.get("expr", {})
                        if tag(target.get("kind", {})) == "Path":
                            captures.add(self.path(target["kind"]["path"]))
                if captures:
                    base = self.ty(self.reference_inner(declared_type))
                    self.accumulators[plain_name] = (base, captures)
                    capture_types = ", ".join(self.binding_types.get(name, "_") for name in sorted(captures))
                    return f"{plain_name}: AccFn({capture_types}) -> {base} = {self.expr(init)};"
            if declared_type is not None:
                type_for_binding = declared_type
                if tag(declared_type.get("kind", declared_type)) == "Ref":
                    type_for_binding = self.reference_inner(declared_type)
                self.binding_types.setdefault(plain_name, self.ty(type_for_binding))
            if (
                explicit_type is not None
                and init is None
                and pattern.get("kind", {}).get("mode", {}).get("mut")
                and tag(declared_type.get("kind", declared_type)) == "Ref"
                and self.is_mutable_reference(declared_type)
            ):
                if self.reference_depth(declared_type) >= 2:
                    spec = self.nested_accumulators.get(plain_name, {"base": self.ty(self.reference_base(declared_type)), "captures": set(), "count": 0})
                    self.nested_accumulators[plain_name] = spec
                    base_acc = f"AccFn({', '.join(self.binding_types[name] for name in sorted(spec['captures']))}) -> {spec['base']}"
                    return f"{plain_name}: AccFn(({base_acc})^{spec['count']}) -> {base_acc}"
                referenced_type = self.reference_inner(declared_type)
                captures = self.accumulators.get(plain_name, ("", set()))[1]
                capture_types = ", ".join(self.binding_types[name] for name in sorted(captures))
                self.accumulators[plain_name] = (self.ty(referenced_type), captures)
                return f"{plain_name}: AccFn({capture_types}) -> {self.ty(referenced_type)}"
            if explicit_type is not None and tag(declared_type.get("kind", declared_type)) == "Ref":
                referenced_type = self.reference_inner(declared_type)
                if self.is_mutable_reference(declared_type):
                    if not isinstance(init, dict) or tag(init.get("kind", {})) != "AddrOf":
                        raise UnsupportedHIR("mutable reference declaration has no address-of initializer")
                    borrowed = init["kind"].get("expr")
                    captures = sorted(self.referenced_names(borrowed) & self.mutable_bindings)
                    capture_text = ", ".join(captures)
                    return (
                        f"{plain_name}: AccFn({capture_text}) -> {self.ty(referenced_type)} = "
                        f"accfn|{capture_text}| {self.expr(borrowed)};"
                    )
                # `let y: &T = &e` becomes `y: T = e`.
                return f"{plain_name}: {self.ty(referenced_type)} = {self.expr(init['kind'].get('expr', init))};"

            separator = " " if pattern.get("kind", {}).get("mode", {}).get("mut") else ": "
            if self.repeat_language and explicit_type is None:
                result = plain_name
            else:
                result = f"{plain_name}{separator}{self.ty(declared_type)}"
            if init is not None:
                result += " = " + self.expr(init)
            return result + ";"
        raise fail(t or "statement", kind)

    def block(self, value: dict[str, Any], expression: bool = False) -> str:
        level = getattr(self, "level", 0)
        old = self.level
        saved_accumulators = self.accumulators.copy()
        saved_nested = self.nested_accumulators.copy()
        saved_nested_seen = self.nested_seen.copy()
        self.prepare_accumulators(value.get("stmts", []))
        lines = ["{"]
        self.level = level + 1
        for statement in value.get("stmts", []):
            rendered = self.stmt(statement, self.level)
            rendered = rendered.replace("\n", "\n" + self.indent * self.level)
            lines.append(self.indent * self.level + rendered)
        if value.get("expr") is not None:
            setup, rendered = self.render_expression(value["expr"], self.level)
            lines.extend(self.indent * self.level + line for line in setup)
            lines.append(self.indent * self.level + rendered)
        self.level = old
        self.accumulators = saved_accumulators
        self.nested_accumulators = saved_nested
        self.nested_seen = saved_nested_seen
        lines.append(self.indent * level + "}")
        return "\n".join(lines)

    def prepare_accumulators(self, statements: list[dict[str, Any]]) -> None:
        """Discover captures before emitting a block.

        A declaration such as `let mut z: &mut T;` has no initializer, so its
        AccFn parameter list can only be known by looking at later assignments.
        """
        declarations: dict[str, str] = {}
        nested_declarations: dict[str, str] = {}
        for statement in statements:
            kind = statement.get("kind", {})
            if tag(kind) == "Let":
                let = kind["let"]
                pattern = let.get("pat", {}).get("kind", {})
                ty = let.get("ty")
                if pattern.get("mode", {}).get("mut") and ty is not None:
                    value_type = ty
                    if tag(ty.get("kind", ty)) == "Ref":
                        value_type = self.reference_inner(ty)
                    self.mutable_bindings.add(self.name(pattern["ident"]))
                    self.binding_types.setdefault(self.name(pattern["ident"]), self.ty(value_type))
                if (
                    pattern.get("mode", {}).get("mut")
                    and ty is not None
                    and tag(ty.get("kind", ty)) == "Ref"
                    and self.is_mutable_reference(ty)
                    and let.get("init") is None
                ):
                    declaration_name = self.name(pattern["ident"])
                    if self.reference_depth(ty) >= 2:
                        nested_declarations[declaration_name] = self.ty(self.reference_base(ty))
                    else:
                        declarations[declaration_name] = self.ty(self.reference_inner(ty))

        for name, value_type in declarations.items():
            captures: set[str] = set()
            for statement in statements:
                kind = statement.get("kind", {})
                if tag(kind) != "Semi" or not self._is_accumulator_assignment(kind.get("expr"), name):
                    continue
                rhs = kind["expr"]["kind"]["right"]["kind"].get("expr")
                captures.update(self.referenced_names(rhs) & self.mutable_bindings)
            self.accumulators[name] = (value_type, captures)

        for name, base in nested_declarations.items():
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
        except (KeyError, UnsupportedHIR):
            return False
        if left_name not in self.accumulators and left_name not in self.nested_accumulators:
            return False
        if name is not None and left_name != name:
            return False
        right = kind.get("right", {}).get("kind", {})
        # Both z = &mut e and the shorthand z = e are accepted.
        return tag(right) != "AddrOf" or self.is_mutable_reference(right)

    def assignment_name(self, value: dict[str, Any]) -> str:
        kind = value.get("kind", value)
        if tag(kind) == "Path":
            return self.path(kind["path"])
        if tag(kind) == "Unary" and kind.get("op") == "Deref":
            return self.assignment_name(kind["expr"])
        raise fail("assignment target", kind)

    def call_arg(self, value: dict[str, Any]) -> str:
        """Translate a function argument according to repeat borrow rules."""
        kind = value.get("kind", value)
        t = tag(kind)

        # f(&x) -> call f(x), f(&mut x) -> call f(ref x), and nested
        # mutable borrows have the same `ref x` representation.
        if t == "AddrOf":
            inner = kind.get("expr", {})
            if self.deref_depth(inner) == 0 and tag(inner.get("kind", {})) == "AddrOf":
                inner = inner["kind"].get("expr", {})
            if self.is_mutable_reference(kind):
                return "ref " + self.expr(inner)
            return self.expr(inner)

        # Accumulator values are called with their captured references.
        if t == "Path":
            name = self.path(kind["path"])
            if name in self.accumulators:
                captures = ", ".join(sorted(self.accumulators[name][1]))
                return f"{name}(" + ", ".join(f"ref {v}" for v in sorted(self.accumulators[name][1])) + ")"
            if name in self.nested_accumulators:
                spec = self.nested_accumulators[name]
                fresh = ", ".join(f"\\{name}{i}" for i in range(1, spec["count"] + 1))
                refs = ", ".join(f"ref {v}" for v in sorted(spec["captures"]))
                return f"{name}({fresh})({refs})"
            return self.expr(value)

        if t == "Unary" and kind.get("op") == "Deref":
            base = kind.get("expr", {})
            name = self.assignment_name(base)
            depth = self.deref_depth(value)
            if name in self.accumulators:
                captures = ", ".join(sorted(self.accumulators[name][1]))
                return f"{name}({captures})"
            if name in self.nested_accumulators:
                spec = self.nested_accumulators[name]
                fresh = ", ".join(f"\\{name}{i}" for i in range(1, spec["count"] + 1))
                arguments = sorted(spec["captures"])
                if depth < 2:
                    arguments = [f"ref {v}" for v in arguments]
                return f"{name}({fresh})({', '.join(arguments)})"
            return self.expr(value)

        return self.expr(value)

    def call_value_arg(self, value: dict[str, Any]) -> str:
        """Call-site expression e_i, with borrow syntax removed."""
        kind = value.get("kind", value)
        if tag(kind) == "AddrOf":
            inner = kind.get("expr", {})
            while tag(inner.get("kind", {})) == "AddrOf":
                inner = inner["kind"].get("expr", {})
            return self.expr(inner)
        return self.expr(value)

    def deref_depth(self, value: dict[str, Any]) -> int:
        kind = value.get("kind", value)
        if tag(kind) == "Unary" and kind.get("op") == "Deref":
            return 1 + self.deref_depth(kind["expr"])
        return 0

    def item(self, item: dict[str, Any], level: int = 0) -> str:
        kind = item.get("kind", {})
        t = tag(kind)
        if t == "Macro":
            # Macro invocations have already been expanded by rustc.  The
            # definition is metadata, not a source item needed by the
            # repeat-language output.
            return ""
        if t == "Fn":
            sig = kind["sig"]
            function_name = self.name(kind["ident"])
            function = self.functions.get(function_name, {})
            args = []
            params = kind["body"].get("params", [])
            input_types = sig["decl"].get("inputs", [])
            for index, parameter in enumerate(params):
                input_type = input_types[index] if index < len(input_types) else None
                if parameter["pat"]["kind"].get("mode", {}).get("mut"):
                    self.mutable_bindings.add(self.name(parameter["pat"]["kind"]["ident"]))
                self.binding_types[self.name(parameter["pat"]["kind"]["ident"])] = self.function_type(input_type)
                args.append(self.pat(parameter["pat"]) + ": " + self.function_type(input_type))
            output = sig["decl"].get("output", {})
            if function.get("returns_mut_ref"):
                result_type = function["return_type"]
                input_types_text = ", ".join(function["mutable_input_types"])
                args.insert(0, f"\\result: AccFn({input_types_text}) -> {result_type}")
                body = kind["body"]["value"]["kind"]["block"]
                return_expr = None
                ordinary_statements = []
                for statement in body.get("stmts", []):
                    expression = statement.get("kind", {}).get("expr", {})
                    if tag(expression.get("kind", {})) == "Ret":
                        return_expr = expression["kind"].get("expr")
                    else:
                        ordinary_statements.append(statement)
                lines = ["{", self.indent + "\\break = NO_BREAK;"]
                self.level = 1
                for statement in ordinary_statements:
                    lines.append(self.indent * 1 + self.stmt(statement, 1))
                if return_expr is not None and tag(return_expr.get("kind", {})) == "AddrOf":
                    return_expr = return_expr["kind"].get("expr")
                mutable_parameter_names = [
                    self.name(params[index]["pat"]["kind"]["ident"])
                    for index, input_type in enumerate(input_types)
                    if index < len(params) and self.is_mutable_reference(input_type)
                ]
                lines.extend([
                    self.indent + f"\\result = accfn|{', '.join(mutable_parameter_names)}| {self.expr(return_expr)};",
                    self.indent + "\\break = BREAK_RETURN;",
                    self.indent + "if true return;",
                    "}",
                ])
                self.level = 0
                return f"fn {function_name}({', '.join(args)}) " + "\n".join(lines)
            return f"fn {function_name}({', '.join(args)})" + self.return_type(output) + " " + self.block(kind["body"]["value"]["kind"]["block"])
        if t == "Use":
            path = self.path(kind["path"])
            # rustc inserts this prelude import into HIR; it was not written
            # by the user and should not be reproduced in generated source.
            if path.startswith("{{root}}::"):
                return ""
            if path.startswith("std::prelude::rust_"):
                return ""
            return "use " + path + ";"
        if t == "ExternCrate":
            return "extern crate " + self.name(kind["ident"]) + ";"
        if t == "TyAlias":
            return f"type {self.name(kind['ident'])} = {self.ty(kind['ty'])};"
        raise fail(t or "item", kind)

    def return_type(self, output: dict[str, Any]) -> str:
        if "DefaultReturn" in output:
            return ""
        if "Return" in output:
            return " -> " + self.ty(output["Return"])
        if tag(output) in ("DefaultReturn", "Default") or not output:
            return ""
        if tag(output) == "Return":
            return " -> " + self.ty(output.get("ty"))
        return ""

    def crate(self, data: dict[str, Any]) -> str:
        self.level = 0
        root = data.get("crate", data)
        for mapping in root.get("types", []):
            owner = mapping["hir_id"]["owner"]["def_id"]["local_def_index"]
            local = mapping["hir_id"]["local_id"]
            self.type_map[(owner, local)] = mapping["ty"]
        mod = root["top_mod"]
        for item in mod.get("items", []):
            kind = item.get("kind", {})
            if tag(kind) != "Fn":
                continue
            output = kind["sig"]["decl"].get("output", {})
            return_node = output.get("Return") if isinstance(output, dict) else None
            returns_mut_ref = isinstance(return_node, dict) and self.is_mutable_reference(return_node)
            mutable_inputs = []
            mutable_input_types = []
            for input_type in kind["sig"]["decl"].get("inputs", []):
                if self.is_mutable_reference(input_type):
                    mutable_inputs.append(input_type)
                    mutable_input_types.append(self.function_type(input_type))
            if returns_mut_ref:
                self.functions[self.name(kind["ident"])] = {
                    "returns_mut_ref": True,
                    "return_type": self.function_type(return_node),
                    "mutable_input_types": mutable_input_types,
                    "mutable_input_count": len(mutable_inputs),
                }
        items = [self.item(item) for item in mod.get("items", [])]
        rendered = [item for item in items if item]
        rendered.extend(self.helpers)
        return "\n\n".join(rendered) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="wrapper JSON file")
    parser.add_argument("-o", "--output", type=Path, help="Rust output file (default: stdout)")
    parser.add_argument("--rust", action="store_true", help="emit Rust let/borrow syntax instead of repeat-language syntax")
    args = parser.parse_args()
    try:
        data = json.loads(args.input.read_text(encoding="utf-8"))
        rust = RustWriter(repeat_language=not args.rust).crate(data)
        if args.output:
            args.output.write_text(rust, encoding="utf-8")
        else:
            sys.stdout.write(rust)
        return 0
    except (OSError, json.JSONDecodeError, KeyError, TypeError, UnsupportedHIR) as exc:
        print(f"hir_to_rust.py: error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
