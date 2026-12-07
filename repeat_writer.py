"""HIR writer used by the repeat-language translation stage."""

from __future__ import annotations

import json
import re
from typing import Any

from context import TranslationContext
from control_flow import ControlFlowTranslator
from hir_utils import HIRUtils, fail, tag
from references import ReferenceTranslator
from translation import Translation

BINOPS = {
    "Add": "+", "Sub": "-", "Mul": "*", "Div": "/", "Rem": "%",
    "And": "&&", "Or": "||", "BitXor": "^", "BitAnd": "&",
    "BitOr": "|", "Shl": "<<", "Shr": ">>", "Eq": "==", "Lt": "<",
    "Le": "<=", "Ne": "!=", "Ge": ">=", "Gt": ">",
}

class RustWriter:
    def __init__(self, indent: str = "    ") -> None:
        self.context = TranslationContext(indent=indent)
        self.hir = HIRUtils(self.context, self.expr)
        self.references = ReferenceTranslator(self.context, self.hir, self.expr)
        self.control = ControlFlowTranslator(
            self.context,
            self.hir,
            self.references,
            self.tr1,
            self.expr,
            self.render_expression,
        )

    @property
    def indent(self) -> str:
        return self.context.indent

    @property
    def mutable_bindings(self) -> set[str]:
        return self.context.mutable_bindings

    @property
    def binding_types(self) -> dict[str, str]:
        return self.context.binding_types

    @property
    def accumulators(self) -> dict[str, tuple[str, set[str]]]:
        return self.context.accumulators

    @accumulators.setter
    def accumulators(self, value: dict[str, tuple[str, set[str]]]) -> None:
        self.context.accumulators = value

    @property
    def nested_accumulators(self) -> dict[str, dict[str, Any]]:
        return self.context.nested_accumulators

    @nested_accumulators.setter
    def nested_accumulators(self, value: dict[str, dict[str, Any]]) -> None:
        self.context.nested_accumulators = value

    @property
    def nested_seen(self) -> dict[str, int]:
        return self.context.nested_seen

    @nested_seen.setter
    def nested_seen(self, value: dict[str, int]) -> None:
        self.context.nested_seen = value

    @property
    def type_map(self) -> dict[tuple[int, int], dict[str, Any]]:
        return self.context.type_map

    @property
    def functions(self) -> dict[str, dict[str, Any]]:
        return self.context.functions

    @property
    def control_stack(self) -> list[dict[str, Any]]:
        return self.context.control_stack

    @property
    def level(self) -> int:
        return self.context.level

    @level.setter
    def level(self, value: int) -> None:
        self.context.level = value

    def fresh(self, stem: str) -> str:
        return self.hir.fresh(stem)

    def name(self, ident: dict[str, Any]) -> str:
        return self.hir.name(ident)

    def path(self, value: dict[str, Any]) -> str:
        return self.hir.path(value)

    def pat(self, value: dict[str, Any]) -> str:
        return self.hir.pat(value)

    def ty(self, value: dict[str, Any] | None) -> str:
        return self.hir.ty(value)

    def function_type(self, value: dict[str, Any] | None) -> str:
        return self.hir.function_type(value)

    def is_mutable_reference(self, value: dict[str, Any]) -> bool:
        return self.hir.is_mutable_reference(value)

    def reference_inner(self, value: dict[str, Any]) -> dict[str, Any]:
        return self.hir.reference_inner(value)

    def reference_base(self, value: dict[str, Any]) -> dict[str, Any]:
        return self.hir.reference_base(value)

    def reference_depth(self, value: dict[str, Any]) -> int:
        return self.hir.reference_depth(value)

    def deref_depth(self, value: dict[str, Any]) -> int:
        return self.references.deref_depth(value)

    def referenced_names(self, value: Any) -> set[str]:
        return self.hir.referenced_names(value)

    def call_arg(self, value: dict[str, Any], expected_type: dict[str, Any] | None = None) -> str:
        return self.references.call_arg(value, expected_type)

    def prepare_accumulators(self, statements: list[dict[str, Any]]) -> None:
        self.references.prepare_accumulators(statements)

    def _is_accumulator_assignment(self, value: dict[str, Any] | None, name: str | None = None) -> bool:
        return self.references._is_accumulator_assignment(value, name)

    def assignment_name(self, value: dict[str, Any]) -> str:
        return self.references.assignment_name(value)

    def tr(self, value: dict[str, Any], level: int = 0) -> Translation:
        """Translate one HIR node into both recursive result parts."""
        if tag(value.get("kind", value)) in {"Semi", "Let", "Item", "Expr"}:
            return self.stmt(value, level)
        return self.expr_statement(value, level)

    def tr1(self, value: dict[str, Any], level: int = 0) -> Translation:
        """Translate a node while preserving its tr1 and tr2 result parts."""
        return self.tr(value, level)

    def tr2(self, result: Translation) -> list[str]:
        """Return the declaration part of a previously translated node."""
        return result.declarations

    def expr_statement(self, value: dict[str, Any], level: int = 0) -> Translation:
        return self.control.expr_statement(value, level)

    def translate_value(self, value: dict[str, Any], level: int = 0) -> Translation:
        return self.control.translate_value(value, level)

    def translate_assignment(self, value: dict[str, Any], level: int = 0) -> Translation:
        return self.control.translate_assignment(value, level)

    def translate_call_assignment(self, lhs_name: str, call: dict[str, Any], result_name: str) -> Translation:
        return self.control.translate_call_assignment(lhs_name, call, result_name)

    def render_call(self, value: dict[str, Any]) -> str:
        return self.control.render_call(value)

    def render_expression(self, value: dict[str, Any], level: int = 0) -> Translation:
        kind = value.get("kind", value)
        if tag(kind) in {"If", "Loop", "Block"} or (
            tag(kind) == "Binary" and kind.get("op", {}).get("node") in {"And", "Or"}
        ):
            return self.translate_value(kind, level)
        return Translation(value=self.expr(value))

    def expr(self, value: dict[str, Any]) -> str:
        """Render an expression that can stay on one RepeatRust line."""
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
            translated = self.expr_statement(value, getattr(self, "level", 0))
            return " ".join(translated.statements)
        if t in {"If", "Loop"} or (t == "Binary" and kind.get("op", {}).get("node") in {"And", "Or"}):
            translated = self.translate_value(kind, getattr(self, "level", 0))
            return "{ " + " ".join(translated.statements + [translated.value or ""]) + " }"
        if t == "DropTemps":
            return self.expr(kind["expr"])
        if t == "Type":
            return self.expr(kind["expr"])
        if t == "Cast":
            return f"({self.expr(kind['expr'])} as {self.ty(kind['ty'])})"
        if t == "Block":
            return self.block(kind["block"], expression=True)
        if t == "AddrOf":
            return self.expr(kind["expr"])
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
                return self.call_arg(value)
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

    def _stmt_text(self, value: dict[str, Any], level: int) -> str | Translation:
        kind = value.get("kind", value)
        t = tag(kind)
        if t == "Semi":
            expression_kind = kind.get("expr", {}).get("kind", {})
            if tag(expression_kind) in {"Break", "Continue", "Ret", "If", "Loop", "Block", "Match", "Call", "MethodCall"}:
                return self.tr1(kind["expr"], level)
            if tag(expression_kind) == "AssignOp":
                return self.translate_assign_op(expression_kind, level)
            if self._is_accumulator_assignment(kind["expr"]):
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
                                raise ValueError("nested accumulator assignment must use &mut&mut")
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
                    rhs = {"kind": {"serde_tag": "Unary", "op": "Deref", "expr": rhs}}
                return f"{name} = accfn|{capture_text}| {self.expr(rhs)};"
            assignment = kind.get("expr", {}).get("kind", {})
            left = assignment.get("left", {})
            if (
                tag(assignment) == "Assign"
                and tag(left.get("kind", {})) == "Unary"
                and left["kind"].get("op") == "Deref"
            ):
                return f"{self.assignment_name(left)} = {self.expr(assignment['right'])}"
            if tag(expression_kind) == "Assign":
                return self.translate_assignment(expression_kind, level)
            if tag(kind.get("expr", {}).get("kind", {})) == "Ret":
                return self.tr1(kind["expr"], level)
            return self.expr(kind["expr"])
        if t == "Expr":
            return self.tr1(kind["expr"], level)
        if t == "Ret":
            return self.tr1(kind, level)
        if t == "Let":
            let = kind["let"]
            pattern = let["pat"]
            name = self.pat(pattern)
            plain_name = name.removeprefix("mut ")
            if isinstance(pattern.get("kind"), dict) and pattern["kind"].get("mode", {}).get("mut"):
                self.mutable_bindings.add(plain_name)

            declared_type = let.get("ty")
            explicit_type = declared_type
            init = let.get("init")
            init_kind = init.get("kind", {}) if init is not None else {}
            if init is not None and (tag(init_kind) in {"If", "Loop", "Block", "Match"} or (tag(init_kind) == "Binary" and init_kind.get("op", {}).get("node") in {"And", "Or"})):
                translated = self.render_expression(init, level)
                plain_name = name.removeprefix("mut ")
                if pattern.get("kind", {}).get("mode", {}).get("mut"):
                    self.mutable_bindings.add(plain_name)
                if declared_type is not None:
                    self.binding_types.setdefault(plain_name, self.ty(declared_type))
                translated.statements.append(f"{plain_name} = {translated.value};")
                return translated
            if declared_type is None and isinstance(init, dict):
                owner = init.get("hir_id", {}).get("owner", {}).get("def_id", {}).get("local_def_index")
                local = init.get("hir_id", {}).get("local_id")
                declared_type = self.type_map.get((owner, local))
            if declared_type is not None and tag(declared_type.get("kind", declared_type)) == "Ref":
                self.binding_types.setdefault(plain_name, self.ty(self.reference_base(declared_type)))
            if isinstance(init, dict) and tag(init.get("kind", {})) == "Call":
                return self.translate_call_assignment(plain_name, init["kind"], "\\res" + plain_name)
            if (
                declared_type is not None
                and tag(declared_type.get("kind", declared_type)) == "Ref"
                and self.is_mutable_reference(declared_type)
                and isinstance(init, dict)
                and tag(init.get("kind", {})) == "AddrOf"
            ):
                depth = self.reference_depth(declared_type)
                current = init
                for _ in range(depth):
                    current = current["kind"].get("expr", current)
                captures = sorted(self.referenced_names(current) & self.mutable_bindings)
                capture_text = ", ".join(captures)
                if depth >= 2:
                    for index in range(depth, 0, -1):
                        if index == depth:
                            value = self.expr(current)
                            if captures:
                                value = f"accfn|{capture_text}| {value}"
                            setup = [f"\\{plain_name}{index} = {value}"]
                        else:
                            setup.append(
                                f"\\{plain_name}{index} = accfn|\\{plain_name}{index + 1}| "
                                f"\\{plain_name}{index + 1}"
                            )
                    setup.append(
                        f"{plain_name} = accfn|\\{plain_name}1| \\{plain_name}1"
                    )
                    self.nested_accumulators[plain_name] = {
                        "base": self.ty(self.reference_base(declared_type)),
                        "captures": set(captures),
                        "count": 1,
                        "inner_refs": [f"\\{plain_name}{depth}"],
                    }
                    self.nested_seen[plain_name] = 1
                    return "\n".join(setup)
                self.accumulators[plain_name] = (self.ty(self.reference_base(declared_type)), set(captures))
                return f"{plain_name}: AccFn({', '.join(self.binding_types.get(name, '_') for name in captures)}) -> {self.ty(self.reference_base(declared_type))} = accfn|{capture_text}| {self.expr(current)}"
            if (
                explicit_type is None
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
                        raise ValueError("mutable reference declaration has no address-of initializer")
                    borrowed = init["kind"].get("expr")
                    captures = sorted(self.referenced_names(borrowed) & self.mutable_bindings)
                    capture_text = ", ".join(captures)
                    return (
                        f"{plain_name}: AccFn({capture_text}) -> {self.ty(referenced_type)} = "
                        f"accfn|{capture_text}| {self.expr(borrowed)};"
                    )
                return f"{plain_name}: {self.ty(referenced_type)} = {self.expr(init['kind'].get('expr', init))};"

            separator = ": "
            if explicit_type is None:
                result = plain_name
            else:
                result = f"{plain_name}{separator}{self.ty(declared_type)}"
            if init is not None:
                result += " = " + self.expr(init)
            return result + ";"
        raise fail(t or "statement", kind)

    def stmt(self, value: dict[str, Any], level: int) -> Translation:
        """Translate one HIR statement into its tr1/tr2 parts."""
        translated = self._stmt_text(value, level)
        if isinstance(translated, Translation):
            return translated
        return Translation.statement(translated)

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
            rendered = self.tr1(statement, self.level)
            lines.extend(self.indent * self.level + line for line in rendered.statements)
        if value.get("expr") is not None:
            rendered = self.render_expression(value["expr"], self.level)
            lines.extend(self.indent * self.level + line for line in rendered.statements)
            lines.append(self.indent * self.level + (rendered.value or ""))
        self.level = old
        self.accumulators = saved_accumulators
        self.nested_accumulators = saved_nested
        self.nested_seen = saved_nested_seen
        lines.append(self.indent * level + "}")
        return "\n".join(lines)

    def item(self, item: dict[str, Any], level: int = 0) -> Translation:
        kind = item.get("kind", {})
        t = tag(kind)
        if t == "Macro":
            return Translation()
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

            if function.get("returns_value"):
                if function.get("returns_mut_ref"):
                    result_type = function["return_type"]
                    input_types_text = ", ".join(function["mutable_input_types"])
                    args.insert(0, f"\\result: AccFn({input_types_text}) -> {result_type}")
                else:
                    args.insert(0, f"\\result: {function['return_type']}")

            block = kind["body"]["value"]["kind"]["block"]
            if function.get("returns_mut_ref"):
                return_expr = None
                ordinary_statements = []
                for statement in block.get("stmts", []):
                    expression = statement.get("kind", {}).get("expr", {})
                    if tag(expression.get("kind", {})) == "Ret":
                        return_expr = expression["kind"].get("expr")
                    else:
                        ordinary_statements.append(statement)
                lines = ["{", self.indent + "\\break = NO_BREAK"]
                body_translation = Translation()
                self.control_stack.append({"label": None, "result": None})
                self.level = 1
                for statement in ordinary_statements:
                    translated = self.tr1(statement, 1)
                    body_translation = body_translation.then(translated)
                    lines.extend(self.indent * 1 + line for line in translated.statements)
                self.control_stack.pop()
                if return_expr is not None and tag(return_expr.get("kind", {})) == "AddrOf":
                    return_expr = return_expr["kind"].get("expr")
                mutable_parameter_names = [
                    self.name(params[index]["pat"]["kind"]["ident"])
                    for index, input_type in enumerate(input_types)
                    if index < len(params) and self.is_mutable_reference(input_type)
                ]
                lines.extend([
                    self.indent + f"\\result = accfn|{', '.join(mutable_parameter_names)}| {self.expr(return_expr)}",
                    self.indent + "\\break = BREAK_RETURN",
                    self.indent + "if true return",
                    "}",
                ])
                self.level = 0
                return Translation(
                    statements=[f"fn {function_name}({', '.join(args)}) " + "\n".join(lines)],
                    declarations=body_translation.declarations,
                )
            body = self.function_body(block, function.get("returns_value", False))
            return Translation(
                statements=[f"fn {function_name}({', '.join(args)}) " + body.statements[0]],
                declarations=body.declarations,
            )
        if t == "Use":
            path = self.path(kind["path"])
            if path.startswith("{{root}}::"):
                return Translation()
            if path.startswith("std::prelude::rust_"):
                return Translation()
            return Translation.statement("use " + path)
        if t == "ExternCrate":
            return Translation()
        if t == "TyAlias":
            return Translation.statement(f"type {self.name(kind['ident'])} = {self.ty(kind['ty'])}")
        raise fail(t or "item", kind)

    def function_body(self, block: dict[str, Any], returns_value: bool) -> Translation:
        # Accumulator declarations are scoped to the function body.  Without
        # preparing them here, a previous function can leave stale capture
        # information in the shared translation context.
        saved_accumulators = self.accumulators.copy()
        saved_nested = self.nested_accumulators.copy()
        saved_nested_seen = self.nested_seen.copy()
        self.prepare_accumulators(block.get("stmts", []))
        lines = ["{", self.indent + "\\break = NO_BREAK"]
        translated_body = Translation()
        self.control_stack.append({"label": None, "result": None})
        self.level = 1
        for statement in block.get("stmts", []):
            rendered = self.tr1(statement, 1)
            translated_body = translated_body.then(rendered)
            lines.extend(self.indent + line for line in rendered.statements)

        final = block.get("expr")
        if returns_value and final is not None:
            final_translation = self.render_expression(final, 1)
            translated_body = translated_body.then(final_translation)
            expression = final_translation.value or ""
            lines.extend(self.indent + line for line in final_translation.statements)
            lines.extend([
                self.indent + f"\\result = {expression}",
                self.indent + "\\break = BREAK_RETURN",
                self.indent + "if true return",
            ])
        elif final is not None:
            rendered = self.tr1(final, 1)
            translated_body = translated_body.then(rendered)
            lines.extend(self.indent + line for line in rendered.statements)
        self.control_stack.pop()
        self.level = 0
        self.accumulators = saved_accumulators
        self.nested_accumulators = saved_nested
        self.nested_seen = saved_nested_seen
        lines.append("}")
        return Translation(statements=["\n".join(lines)], declarations=translated_body.declarations)

    def crate(self, data: dict[str, Any]) -> str:
        # First collect function signatures, then translate their bodies.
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
            returns_value = return_node is not None
            mutable_inputs = []
            mutable_input_types = []
            for input_type in kind["sig"]["decl"].get("inputs", []):
                if self.is_mutable_reference(input_type):
                    mutable_inputs.append(input_type)
                    mutable_input_types.append(self.function_type(input_type))
            if returns_mut_ref:
                self.functions[self.name(kind["ident"])] = {
                    "returns_value": True,
                    "returns_mut_ref": True,
                    "return_type": self.function_type(return_node),
                    "mutable_input_types": mutable_input_types,
                    "mutable_input_count": len(mutable_inputs),
                    "input_types": kind["sig"]["decl"].get("inputs", []),
                }
            else:
                self.functions[self.name(kind["ident"])] = {
                    "returns_value": returns_value,
                    "return_type": self.function_type(return_node) if returns_value else "()",
                    "input_types": kind["sig"]["decl"].get("inputs", []),
                }
        translated_items = [self.item(item) for item in mod.get("items", [])]
        rendered = [statement for item in translated_items for statement in item.statements if statement]
        declarations = [declaration for item in translated_items for declaration in self.tr2(item) if declaration]
        rendered.extend(declarations)
        output = "\n\n".join(rendered)
        output = re.sub(r";(?=\s*(?://[^\n]*)?(?:\n|$))", "", output)
        return output + "\n"
