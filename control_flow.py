"""Control-flow lowering for the recursive RepeatRust translation."""

from __future__ import annotations

from typing import Any, Callable

from context import TranslationContext
from hir_utils import HIRUtils, fail, tag
from references import ReferenceTranslator
from translation import Translation


class ControlFlowTranslator:
    """Implement tr1/tr2 lowering for control-flow expressions."""

    def __init__(
        self,
        context: TranslationContext,
        hir: HIRUtils,
        references: ReferenceTranslator,
        translate_statement: Callable[[dict[str, Any], int], Translation],
        expression_renderer: Callable[[dict[str, Any]], str],
        render_expression: Callable[[dict[str, Any], int], Translation],
    ) -> None:
        self.context = context
        self.hir = hir
        self.references = references
        self.translate_statement = translate_statement
        self.expression_renderer = expression_renderer
        self._render_expression = render_expression

    @property
    def indent(self) -> str:
        return self.context.indent

    @property
    def control_stack(self) -> list[dict[str, Any]]:
        return self.context.control_stack

    @property
    def helper_names(self) -> set[str]:
        return self.context.helper_names

    @property
    def functions(self) -> dict[str, dict[str, Any]]:
        return self.context.functions

    @property
    def accumulators(self) -> dict[str, tuple[str, set[str]]]:
        return self.context.accumulators

    @property
    def mutable_bindings(self) -> set[str]:
        return self.context.mutable_bindings

    def fresh(self, stem: str) -> str:
        return self.hir.fresh(stem)

    def expr(self, value: dict[str, Any]) -> str:
        return self.expression_renderer(value)

    def tr1(self, value: dict[str, Any], level: int) -> Translation:
        return self.translate_statement(value, level)

    def render_expression(self, value: dict[str, Any], level: int) -> Translation:
        return self._render_expression(value, level)

    def name(self, ident: dict[str, Any]) -> str:
        return self.hir.name(ident)

    def path(self, value: dict[str, Any]) -> str:
        return self.hir.path(value)

    def label_name(self, ident: dict[str, Any]) -> str:
        return self.hir.label_name(ident)

    def local_capture_names(self, value: Any) -> list[str]:
        return self.hir.local_capture_names(value)

    def helper_params(self, captures: list[str], extras: list[str] | None = None) -> str:
        return self.hir.helper_params(captures, extras)

    def helper_variables(self, lines: list[str], names: list[str]) -> list[str]:
        return self.hir.helper_variables(lines, names)

    def call_arguments(self, captures: list[str], extras: list[str] | None = None) -> str:
        return self.hir.call_arguments(captures, extras)

    def call_arg(self, value: dict[str, Any], expected_type: dict[str, Any] | None = None) -> str:
        return self.references.call_arg(value, expected_type)

    def referenced_names(self, value: Any) -> set[str]:
        return self.hir.referenced_names(value)

    def expr_statement(self, value: dict[str, Any], level: int = 0) -> Translation:
        kind = value.get("kind", value)
        t = tag(kind)
        if t == "Break":
            return self.translate_break(kind, level)
        if t == "Continue":
            label = kind.get("dest", {}).get("label")
            label_text = self.label_name(label["ident"]) if label else ""
            return Translation.statement(f"continue{(' ' + label_text) if label_text else ''}")
        if t == "Ret":
            return self.translate_return(kind, level)
        if t == "Call":
            return Translation.statement(self.render_call(kind))
        if t in {"If", "Loop", "Block", "Match"} or (t == "Binary" and kind.get("op", {}).get("node") in {"And", "Or"}):
            return self.translate_statement_control(kind, level)
        if t == "Assign":
            return self.translate_assignment(kind, level)
        return Translation.statement(self.expr(value))

    def translate_statement_control(self, kind: dict[str, Any], level: int) -> Translation:
        t = tag(kind)
        if t == "If":
            return self.translate_if(kind, None, level)
        if t == "Loop":
            return self.translate_loop(kind, None, level)
        if t == "Block":
            return self.translate_block(kind, None, level)
        if t == "Binary" and kind.get("op", {}).get("node") in {"And", "Or"}:
            return self.translate_short_circuit(kind, self.fresh("res"), level)
        return Translation.statement(self.expr(kind))

    def translate_value(self, value: dict[str, Any], level: int = 0) -> Translation:
        kind = value.get("kind", value)
        t = tag(kind)
        result = self.fresh("res")
        if t == "If":
            translated = self.translate_if(kind, result, level)
        elif t == "Loop":
            translated = self.translate_loop(kind, result, level)
        elif t == "Block":
            translated = self.translate_block(kind, result, level)
        elif t == "Binary" and kind.get("op", {}).get("node") in {"And", "Or"}:
            translated = self.translate_short_circuit(kind, result, level)
        elif t == "Match":
            return Translation(value=self.expr(value))
        else:
            raise fail(t or "value", kind)
        translated.value = result
        return translated

    def branch_body(self, value: dict[str, Any], result: str | None, level: int) -> Translation:
        kind = value.get("kind", value)
        if tag(kind) == "Block":
            block = kind["block"]
            translated = Translation()
            for statement in block.get("stmts", []):
                translated = translated.then(self.tr1(statement, level))
            final = block.get("expr")
            if final is not None:
                if result is not None:
                    final_translation = self.render_expression(final, level)
                    translated = translated.then(final_translation)
                    translated.statements.append(f"{result} = {final_translation.value}")
                else:
                    translated = translated.then(self.tr1(final, level))
            return translated
        if result is None:
            return Translation.statement(self.expr(value))
        translated = self.render_expression(value, level)
        translated.statements.append(f"{result} = {translated.value}")
        return translated

    def translate_if(self, kind: dict[str, Any], result: str | None, level: int) -> Translation:
        """Make two little functions for the two branches."""
        condition = kind["cond"]
        then = kind["then"]
        otherwise = kind.get("els")
        captures = self.local_capture_names([condition, then, otherwise])
        cond_name = self.fresh("ifcond")
        if_name = self.fresh("if")
        else_name = self.fresh("else")
        self.helper_names.update({if_name, else_name})
        inherited = self.control_stack[-1].copy() if self.control_stack else {"label": None, "result": result}
        extra = [cond_name]
        for name in (result, inherited.get("result"), "\\break"):
            if name is not None and name not in extra:
                extra.append(name)

        if_lines = [f"fn {if_name}({self.helper_params(captures, extra)}) {{", f"{self.indent}{cond_name} = {self.expr(condition)}", f"{self.indent}if false == {cond_name} return"]
        self.control_stack.append(inherited)
        then_translation = self.branch_body(then, result, level + 1)
        self.control_stack.pop()
        if_lines.extend(self.indent + line for line in then_translation.statements)
        if_lines.append("}")

        else_lines = [f"fn {else_name}({self.helper_params(captures, extra)}) {{", f"{self.indent}if true == {cond_name} return"]
        if otherwise is not None:
            self.control_stack.append(inherited.copy())
            else_translation = self.branch_body(otherwise, result, level + 1)
            self.control_stack.pop()
            else_lines.extend(self.indent + line for line in else_translation.statements)
        else:
            else_translation = Translation()
        else_lines.append("}")
        helper_extra = self.helper_variables(if_lines[1:] + else_lines[1:], extra)
        if_lines[0] = f"fn {if_name}({self.helper_params(captures, helper_extra)}) {{"
        else_lines[0] = f"fn {else_name}({self.helper_params(captures, helper_extra)}) {{"
        refs = self.call_arguments(captures, helper_extra)
        return Translation(
            statements=[f"call {if_name}({refs})", f"call {else_name}({refs})", "if \\break != NO_BREAK return"],
            declarations=then_translation.declarations + else_translation.declarations + ["\n".join(if_lines), "\n".join(else_lines)],
        )

    def translate_loop(self, kind: dict[str, Any], result: str | None, level: int) -> Translation:
        # repeat at the end makes this helper run again.
        block = kind["block"]
        captures = self.local_capture_names(block)
        loop_name = self.fresh("loop")
        label = kind.get("label")
        label_text = self.label_name(label["ident"]) if label else None
        extras = [result] if result is not None else []
        extras.append("\\break")
        self.helper_names.add(loop_name)
        lines = [f"fn {loop_name}({self.helper_params(captures, extras)}) {{"]
        self.control_stack.append({"label": label_text, "result": result})
        body_translation = Translation()
        for statement in block.get("stmts", []):
            body_translation = body_translation.then(self.tr1(statement, level + 1))
        final = block.get("expr")
        if final is not None:
            if result is not None:
                final_translation = self.render_expression(final, level + 1)
                body_translation = body_translation.then(final_translation)
                body_translation.statements.append(f"{result} = {final_translation.value}")
            else:
                body_translation = body_translation.then(self.tr1(final, level + 1))
        self.control_stack.pop()
        helper_extra = self.helper_variables(body_translation.statements, extras)
        lines[0] = f"fn {loop_name}({self.helper_params(captures, helper_extra)}) {{"
        lines.extend(self.indent + line for line in body_translation.statements)
        lines.extend([f"{self.indent}repeat", "}"])
        refs = self.call_arguments(captures, helper_extra)
        return Translation(
            statements=[f"call {loop_name}({refs})", "if \\break != NO_BREAK return"],
            declarations=body_translation.declarations + ["\n".join(lines)],
        )

    def translate_block(self, kind: dict[str, Any], result: str | None, level: int) -> Translation:
        block = kind["block"]
        captures = self.local_capture_names(block)
        block_name = self.fresh("block")
        self.helper_names.add(block_name)
        label = kind.get("label")
        label_text = self.label_name(label["ident"]) if label else None
        block_result = result or self.fresh("bres")
        extras = [block_result, "\\break"]
        lines = [f"fn {block_name}({self.helper_params(captures, extras)}) {{"]
        self.control_stack.append({"label": label_text, "result": block_result})
        body_translation = Translation()
        for statement in block.get("stmts", []):
            body_translation = body_translation.then(self.tr1(statement, level + 1))
        final = block.get("expr")
        if final is not None:
            final_translation = self.render_expression(final, level + 1)
            body_translation = body_translation.then(final_translation)
            body_translation.statements.append(f"{block_result} = {final_translation.value}")
        self.control_stack.pop()
        helper_extra = self.helper_variables(body_translation.statements, extras)
        lines[0] = f"fn {block_name}({self.helper_params(captures, helper_extra)}) {{"
        lines.extend(self.indent + line for line in body_translation.statements)
        lines.append("}")
        guard = f" & \\break != {label_text}" if label_text else ""
        result_assignment = [f"{result} = {block_result}"] if result and result != block_result else []
        return Translation(
            statements=[
                f"call {block_name}({self.call_arguments(captures, helper_extra)})",
                f"if \\break != NO_BREAK{guard} return",
                "\\break = NO_BREAK",
            ] + result_assignment,
            declarations=body_translation.declarations + ["\n".join(lines)],
        )

    def translate_short_circuit(self, kind: dict[str, Any], result: str, level: int) -> Translation:
        op = kind["op"]["node"]
        stem = "and" if op == "And" else "or"
        check = "false" if op == "And" else "true"
        helper_name = self.fresh(stem)
        self.helper_names.add(helper_name)
        captures = self.local_capture_names([kind["left"], kind["right"]])
        result_name = self.fresh("and_res" if op == "And" else "or_res")
        extras = [result_name, "\\break"]
        lines = [f"fn {helper_name}({self.helper_params(captures, extras)}) {{", f"{self.indent}{result_name} = {self.expr(kind['left'])}", f"{self.indent}if {check} == {result_name} return", f"{self.indent}{result_name} = {self.expr(kind['right'])}", "}"]
        helper_extra = self.helper_variables(lines[1:-1], extras)
        lines[0] = f"fn {helper_name}({self.helper_params(captures, helper_extra)}) {{"
        return Translation(
            statements=[f"call {helper_name}({self.call_arguments(captures, helper_extra)})", "if \\break != NO_BREAK return", f"{result} = {result_name}"],
            declarations=["\n".join(lines)],
        )

    def translate_break(self, kind: dict[str, Any], level: int) -> Translation:
        if not self.control_stack:
            return Translation.statement("break")
        context = self.control_stack[-1]
        result = context.get("result")
        expression = kind.get("expr")
        translated = Translation()
        if expression is not None and result is not None:
            expression_translation = self.render_expression(expression, level)
            translated = translated.then(expression_translation)
            translated.statements.append(f"{result} = {expression_translation.value}")
        label = kind.get("dest", {}).get("label")
        label_text = self.label_name(label["ident"]) if label else context.get("label")
        translated.statements.append(f"\\break = {label_text or 'NO_BREAK'}")
        translated.statements.append("if true return")
        return translated

    def translate_return(self, kind: dict[str, Any], level: int) -> Translation:
        expression = kind.get("expr")
        if not self.control_stack:
            return Translation.statement("return" + (" " + self.expr(expression) if expression else ""))
        translated = Translation()
        if expression is not None:
            expression_translation = self.render_expression(expression, level)
            translated = translated.then(expression_translation)
            translated.statements.append(f"\\result = {expression_translation.value}")
        translated.statements.extend(["\\break = BREAK_RETURN", "if true return"])
        return translated

    def translate_assignment(self, kind: dict[str, Any], level: int) -> Translation:
        left = kind["left"]
        right = kind["right"]
        right_kind = right.get("kind", right)
        if tag(right_kind) == "Call":
            return self.translate_call_assignment(self.assignment_name(left), right_kind, self.fresh("res"))
        translated = self.render_expression(right, level)
        translated.statements.append(f"{self.expr(left)} = {translated.value}")
        return translated

    def translate_assign_op(self, kind: dict[str, Any], level: int) -> Translation:
        operators = {"AddAssign": "Add", "SubAssign": "Sub", "MulAssign": "Mul", "DivAssign": "Div", "RemAssign": "Rem", "BitXorAssign": "BitXor", "BitAndAssign": "BitAnd", "BitOrAssign": "BitOr", "ShlAssign": "Shl", "ShrAssign": "Shr"}
        op = kind.get("op", {}).get("node")
        if op not in operators:
            raise fail(f"AssignOp/{op}", kind)
        right = {"kind": {"serde_tag": "Binary", "op": {"node": operators[op]}, "left": kind["left"], "right": kind["right"]}}
        return self.translate_assignment({"left": kind["left"], "right": right}, level)

    def translate_call_assignment(self, lhs_name: str, call: dict[str, Any], result_name: str) -> Translation:
        callee = call.get("callee", {})
        callee_kind = callee.get("kind", callee)
        function_name = self.path(callee_kind["path"]) if tag(callee_kind) == "Path" else self.expr(callee)
        function = self.functions.get(function_name, {"returns_value": True, "return_type": "_"})
        call_lines, _ = self.lower_call(call, result_name=result_name)
        if function.get("returns_mut_ref"):
            arguments = call.get("args", [])
            captures = sorted(self.referenced_names(arguments) & self.mutable_bindings)
            self.accumulators[lhs_name] = (function["return_type"], set(captures))
            capture_text = ", ".join(captures)
            call_lines.append(f"{lhs_name} = accfn|{capture_text}| {result_name}({capture_text})")
        else:
            call_lines.append(f"{lhs_name} = {result_name}")
        return Translation.statement(*call_lines)

    def lower_call(
        self,
        kind: dict[str, Any],
        result_name: str | None = None,
        force_result: bool = False,
    ) -> tuple[list[str], str | None]:
        """Lower a call and evaluate call expressions used as its arguments first."""
        callee = kind.get("callee", {})
        callee_kind = callee.get("kind", callee)
        function_name = self.path(callee_kind["path"]) if tag(callee_kind) == "Path" else self.expr(callee)
        function = self.functions.get(function_name, {})
        input_types = function.get("input_types", [])
        statements: list[str] = []
        arguments: list[str] = []

        for index, argument in enumerate(kind.get("args", [])):
            argument_kind = argument.get("kind", argument)
            expected_type = input_types[index] if index < len(input_types) else None
            if tag(argument_kind) == "Call":
                nested_result = self.fresh("res")
                nested_statements, _ = self.lower_call(
                    argument_kind,
                    result_name=nested_result,
                    force_result=True,
                )
                statements.extend(nested_statements)
                arguments.append(nested_result)
            else:
                arguments.append(self.call_arg(argument, expected_type))

        if result_name is None and (function.get("returns_value", False) or force_result):
            result_name = self.fresh("res")
        if result_name is not None:
            self.context.temporary_results.add(result_name)
        call_args = ([f"ref {result_name}"] if result_name is not None else []) + arguments
        statements.append(f"call {function_name}({', '.join(call_args)})")
        return statements, result_name

    def render_call(self, kind: dict[str, Any]) -> str:
        statements, _ = self.lower_call(kind)
        return "\n".join(statements)
