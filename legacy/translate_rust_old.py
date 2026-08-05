#!/usr/bin/env python3
"""Preprocess Rust, export HIR, and translate the HIR to repeat language.

Usage::

    python translate_rust.py path/to/x.rs

This writes three files beside the input:

    x_clean.rs       normalized Rust source
    x_clean.json     HIR exported by key-rustc
    x_clean.txt      repeat-language translation

The preprocessor intentionally works on Rust tokens and balanced delimiter
groups.  It is not a general Rust parser, but it handles the control-flow
constructs used by this project and leaves macro invocations opaque so that
their token contents are expanded by rustc in the normal way.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from hir_to_rust import RustWriter


class PreprocessError(ValueError):
    """Raised when the token-level preprocessor cannot safely transform input."""


@dataclass
class Token:
    text: str


@dataclass
class Group:
    opening: str
    closing: str
    items: list["Node"]


Node = Token | Group


MULTI_PUNCT = (
    "...", "..=", "<<=", ">>=", "=>", "->", "::", "&&", "||", "==", "!=", "<=", ">=",
    "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<", ">>", "=>",
)
OPENERS = {"(": ")", "[": "]", "{": "}"}
CLOSERS = set(OPENERS.values())
KEYWORDS = {"if", "while", "for", "match"}


def tok(text: str) -> Token:
    return Token(text)


def is_token(node: Node, text: str | None = None) -> bool:
    return isinstance(node, Token) and (text is None or node.text == text)


def token_text(node: Node) -> str | None:
    return node.text if isinstance(node, Token) else None


def lex(source: str) -> list[Token]:
    """Lex enough Rust syntax to preserve literals and delimiters correctly."""
    result: list[Token] = []
    i = 0
    length = len(source)
    while i < length:
        char = source[i]
        if char.isspace():
            i += 1
            continue
        if source.startswith("//", i):
            end = source.find("\n", i + 2)
            i = length if end < 0 else end
            continue
        if source.startswith("/*", i):
            depth = 1
            i += 2
            while i < length and depth:
                if source.startswith("/*", i):
                    depth += 1
                    i += 2
                elif source.startswith("*/", i):
                    depth -= 1
                    i += 2
                else:
                    i += 1
            if depth:
                raise PreprocessError("unterminated block comment")
            continue

        # Raw strings, including r###"..."### forms.
        raw = re.match(r"r(#+)?\"", source[i:])
        if raw:
            hashes = raw.group(1) or ""
            start = i
            i += len(raw.group(0))
            terminator = '"' + hashes + ""
            end = source.find(terminator, i)
            if end < 0:
                raise PreprocessError("unterminated raw string literal")
            i = end + len(terminator)
            result.append(Token(source[start:i]))
            continue

        if char in {'"', "'"}:
            # A lifetime is one token.  A character literal is consumed with
            # its escapes; this prevents its contents from being mistaken for
            # a label or identifier.
            if char == "'" and i + 1 < length and (source[i + 1].isalpha() or source[i + 1] == "_"):
                match = re.match(r"'[A-Za-z_][A-Za-z0-9_]*", source[i:])
                assert match
                result.append(Token(match.group(0)))
                i += len(match.group(0))
                continue
            quote = char
            start = i
            i += 1
            while i < length:
                if source[i] == "\\":
                    i += 2
                elif source[i] == quote:
                    i += 1
                    break
                else:
                    i += 1
            else:
                raise PreprocessError("unterminated string or character literal")
            result.append(Token(source[start:i]))
            continue

        identifier = re.match(r"[A-Za-z_][A-Za-z0-9_]*", source[i:])
        if identifier:
            result.append(Token(identifier.group(0)))
            i += len(identifier.group(0))
            continue

        number = re.match(r"(?:[0-9][A-Za-z0-9_]*(?:\.[0-9A-Za-z_]+)?)", source[i:])
        if number:
            result.append(Token(number.group(0)))
            i += len(number.group(0))
            continue

        matched = next((punct for punct in MULTI_PUNCT if source.startswith(punct, i)), None)
        if matched:
            result.append(Token(matched))
            i += len(matched)
        else:
            result.append(Token(char))
            i += 1
    return result


def group_tokens(tokens: Sequence[Token]) -> list[Node]:
    """Build a balanced delimiter tree from flat lexical tokens."""
    def parse(index: int, closing: str | None) -> tuple[list[Node], int]:
        nodes: list[Node] = []
        while index < len(tokens):
            current = tokens[index].text
            if current in CLOSERS:
                if current != closing:
                    raise PreprocessError(f"unexpected closing delimiter {current!r}")
                return nodes, index + 1
            if current in OPENERS:
                inner, index = parse(index + 1, OPENERS[current])
                nodes.append(Group(current, OPENERS[current], inner))
            else:
                nodes.append(tokens[index])
                index += 1
        if closing is not None:
            raise PreprocessError(f"missing closing delimiter {closing!r}")
        return nodes, index

    nodes, end = parse(0, None)
    if end != len(tokens):
        raise PreprocessError("could not consume all tokens")
    return nodes


def parse_fragment(source: str) -> list[Node]:
    return group_tokens(lex(source))


def render_nodes(nodes: Iterable[Node]) -> str:
    """Render a valid, compact token stream; rustfmt performs final layout."""
    output = ""
    previous: str | None = None
    control_words = {"if", "let", "while", "for", "match", "return", "break", "continue"}

    def add(text: str, space: bool = False) -> None:
        nonlocal output
        if space and output and not output.endswith((" ", "\n")):
            output += " "
        output += text

    for node in nodes:
        if isinstance(node, Group):
            rendered = node.opening + render_nodes(node.items) + node.closing
            if node.opening == "(" and previous not in {None, "(", "[", ".", "::"} and previous in control_words:
                add(rendered, True)
            elif node.opening == "{" and previous is not None and previous not in {"(", "[", "::"}:
                add(rendered, True)
            else:
                add(rendered)
            previous = node.closing
            continue

        text = node.text
        if text in {",", ";"}:
            add(text)
            output += " "
        elif text == ":":
            add(text)
            output += " "
        elif text == "::":
            add(text)
        elif text in {".", "?"}:
            add(text)
        elif text in {")", "]"}:
            add(text)
        elif text in {"=", "==", "!=", "<", ">", "<=", ">=", "+", "-", "*", "/", "%", "&&", "||", "=>", "->", "|", "&", "+=", "-=", "*=", "/=", "%="}:
            add(text, True)
            output += " "
        elif previous in {"(", "[", ".", "::"}:
            add(text)
        elif previous in {"'", "#"}:
            add(text)
        else:
            add(text, previous is not None)
        previous = text
    return output.strip()


def clone_group(group: Group, items: list[Node]) -> Group:
    return Group(group.opening, group.closing, items)


def split_top_level(nodes: Sequence[Node], separator: str) -> list[list[Node]]:
    parts: list[list[Node]] = [[]]
    for node in nodes:
        if is_token(node, separator):
            parts.append([])
        else:
            parts[-1].append(node)
    return [part for part in parts if part]


def final_expression(nodes: Sequence[Node]) -> tuple[list[Node], list[Node]] | None:
    """Return ``(statements, final expression)`` when a sequence has a value."""
    if not nodes or is_token(nodes[-1], ";"):
        return None
    last_semicolon = -1
    for index, node in enumerate(nodes):
        if is_token(node, ";"):
            last_semicolon = index
    expression = list(nodes[last_semicolon + 1:])
    if not expression:
        return None
    return list(nodes[:last_semicolon + 1]), expression


class Preprocessor:
    def __init__(self) -> None:
        self.counters: dict[str, int] = {}
        self.used_labels: set[str] = set()

    def collect_labels(self, nodes: Iterable[Node]) -> None:
        for node in nodes:
            if isinstance(node, Token):
                if node.text.startswith("'"):
                    self.used_labels.add(node.text)
            else:
                self.collect_labels(node.items)

    def fresh(self, stem: str) -> str:
        while True:
            number = self.counters.get(stem, 0) + 1
            self.counters[stem] = number
            candidate = f"'{stem}{number}"
            if candidate not in self.used_labels:
                self.used_labels.add(candidate)
                return candidate

    def fresh_identifier(self, stem: str) -> str:
        number = self.counters.get(stem, 0) + 1
        self.counters[stem] = number
        return f"__{stem}{number}"

    def process(self, nodes: list[Node]) -> list[Node]:
        self.collect_labels(nodes)
        normalized = self.sequence(nodes, [])
        return self.expand_compound_assignments(normalized)

    def expand_compound_assignments(self, nodes: Sequence[Node]) -> list[Node]:
        """Expand Rust assignment operators into ordinary assignments.

        The HIR translator handles ordinary ``Assign`` nodes.  Keeping
        compound assignments in the cleaned Rust would instead produce
        ``AssignOp`` nodes, so normalize e.g. ``*x += y`` to
        ``*x = *x + y`` before exporting HIR.

        Groups are processed recursively, while macro definitions and
        invocations remain opaque because their contents are token input,
        rather than Rust expressions belonging to the source program.
        """
        walked: list[Node] = []
        for index, node in enumerate(nodes):
            if isinstance(node, Group):
                if self.is_macro_group(nodes, index):
                    walked.append(node)
                else:
                    walked.append(clone_group(node, self.expand_compound_assignments(node.items)))
            else:
                walked.append(node)

        operators = {
            "+=": "+", "-=": "-", "*=": "*", "/=": "/", "%=": "%",
            "&=": "&", "|=": "|", "^=": "^", "<<=": "<<", ">>=": ">>",
        }
        index = 0
        while index < len(walked):
            operator = token_text(walked[index])
            if operator not in operators:
                index += 1
                continue

            lhs_start = index - 1
            # A grouped expression can itself be an assignment target, so
            # keep an immediately preceding group as the target.  A group
            # encountered while searching farther back, however, marks the
            # end of the preceding statement (for example `if (...) {}
            # x += 1`).
            if not isinstance(walked[lhs_start], Group):
                while lhs_start >= 0 and token_text(walked[lhs_start]) not in {
                    ";", ",", "=", "=>", "return", "break", "continue",
                }:
                    if isinstance(walked[lhs_start], Group):
                        break
                    lhs_start -= 1
                lhs_start += 1
            rhs_end = next(
                (candidate for candidate in range(index + 1, len(walked)) if is_token(walked[candidate], ";")),
                len(walked),
            )
            lhs = walked[lhs_start:index]
            rhs = walked[index + 1:rhs_end]
            if not lhs or not rhs:
                raise PreprocessError(f"incomplete compound assignment {operator}")

            replacement = [*lhs, tok("="), *lhs, tok(operators[operator]), *rhs]
            walked[lhs_start:rhs_end] = replacement
            index = lhs_start + len(replacement)
        return walked

    def sequence(
        self,
        nodes: Sequence[Node],
        loops: list[dict[str, str]],
        *,
        function_body: bool = False,
    ) -> list[Node]:
        result: list[Node] = []
        index = 0
        while index < len(nodes):
            node = nodes[index]
            text = token_text(node)

            loop_start = self.loop_start(nodes, index)
            if loop_start is not None:
                replacement, index = self.transform_loop(nodes, loop_start, loops)
                result.extend(replacement)
                continue

            if text == "if":
                replacement, index, _ = self.transform_if(nodes, index, loops)
                result.extend(replacement)
                continue

            if text == "match":
                replacement, index = self.transform_match(nodes, index, loops)
                result.extend(replacement)
                continue

            if text == "break":
                replacement, index = self.transform_break(nodes, index, loops)
                result.extend(replacement)
                continue

            if text == "continue":
                replacement, index = self.transform_continue(nodes, index, loops)
                result.extend(replacement)
                continue

            if text == "return":
                # A return expression without a source semicolon is still a
                # statement.  Normalizing it keeps it from being mistaken for
                # the value of an enclosing block.
                end = self.until_semicolon_or_end(nodes, index)
                result.extend(nodes[index:end])
                if end == len(nodes) or not is_token(nodes[end - 1], ";"):
                    result.append(tok(";"))
                index = end
                continue

            if isinstance(node, Group):
                if self.is_macro_group(nodes, index):
                    result.append(node)
                    index += 1
                    continue
                nested = self.sequence(node.items, loops, function_body=self.is_function_body(nodes, index))
                current = clone_group(node, nested)
                if node.opening == "{" and not function_body and not self.is_function_body(nodes, index):
                    if self.is_block_expression(nodes, index):
                        wrapped = self.wrap_value_block(current)
                        result.extend(wrapped)
                        index += 1
                        continue
                result.append(current)
                index += 1
                continue

            result.append(node)
            index += 1
        return result

    @staticmethod
    def until_semicolon_or_end(nodes: Sequence[Node], start: int) -> int:
        for index in range(start, len(nodes)):
            if is_token(nodes[index], ";"):
                return index + 1
        return len(nodes)

    @staticmethod
    def is_macro_group(nodes: Sequence[Node], index: int) -> bool:
        if index == 0:
            return False
        previous = token_text(nodes[index - 1])
        if previous in {"!", "#"}:
            return True
        # A macro_rules definition has the form
        # `macro_rules! name { ... }`; its body is token input and must stay
        # opaque just like an invocation's delimiter group.
        for node in reversed(nodes[max(0, index - 6):index]):
            text = token_text(node)
            if text == "macro_rules":
                return True
            if text in {";", "}"}:
                break
        return False

    @staticmethod
    def is_function_body(nodes: Sequence[Node], index: int) -> bool:
        # The group directly following a function signature is the function
        # body.  Stop at a previous top-level delimiter to avoid mistaking a
        # nested expression for a body.
        seen_fn = False
        for previous in reversed(nodes[max(0, index - 40):index]):
            text = token_text(previous)
            if text == "fn":
                seen_fn = True
                break
            if text in {";", "=", "=>"}:
                break
        return seen_fn

    @staticmethod
    def is_block_expression(nodes: Sequence[Node], index: int) -> bool:
        if index == 0:
            return False
        previous = token_text(nodes[index - 1])
        if previous in {"=", "(", "[", ",", "=>", ":", "return", "break", "unsafe"}:
            return True
        # A block after an operator is also an expression operand.
        return previous in {"+", "-", "*", "/", "%", "&&", "||", "==", "!=", "<", ">", "<=", ">="}

    @staticmethod
    def loop_start(nodes: Sequence[Node], index: int) -> int | None:
        text = token_text(nodes[index])
        if text in {"loop", "while", "for"}:
            return index
        if isinstance(nodes[index], Token) and nodes[index].text.startswith("'"):
            if index + 2 < len(nodes) and is_token(nodes[index + 1], ":") and token_text(nodes[index + 2]) in {"loop", "while", "for"}:
                return index
        return None

    def transform_loop(self, nodes: Sequence[Node], start: int, loops: list[dict[str, str]]) -> tuple[list[Node], int]:
        label: str | None = None
        keyword_index = start
        if start != 0 and isinstance(nodes[start], Token) and nodes[start].text.startswith("'"):
            label = nodes[start].text
            keyword_index = start + 2
        keyword = token_text(nodes[keyword_index])
        assert keyword in {"loop", "while", "for"}

        body_index = next(
            (index for index in range(keyword_index + 1, len(nodes)) if isinstance(nodes[index], Group) and nodes[index].opening == "{"),
            None,
        )
        if body_index is None:
            raise PreprocessError(f"{keyword} has no body")
        prefix = list(nodes[keyword_index + 1:body_index])
        body = nodes[body_index]
        assert isinstance(body, Group)

        if label is None:
            label = self.fresh("l")
        else:
            self.used_labels.add(label)
        continue_label = self.fresh("l")
        loop_info = {"label": label, "continue": continue_label}
        processed_body = self.sequence(body.items, loops + [loop_info])

        # A break with a value is legal for `loop` and labeled blocks, but not
        # for `while` or `for`.  Lower both constructs to `loop` so that the
        # normalized `break 'label ()` form remains valid Rust.
        if keyword == "while":
            condition = self.sequence(prefix, loops)
            iteration = [
                tok("if"), *condition,
                Group("{", "}", processed_body),
                tok("else"),
                Group("{", "}", [tok("break"), tok(label), *parse_fragment("()"), tok(";")]),
            ]
            wrapped_body = Group("{", "}", [
                tok(continue_label), tok(":"), Group("{", "}", iteration),
            ])
            replacement = [tok(label), tok(":"), tok("loop"), wrapped_body]
        elif keyword == "for":
            in_index = next((index for index, node in enumerate(prefix) if is_token(node, "in")), None)
            if in_index is None or in_index == 0 or in_index == len(prefix) - 1:
                raise PreprocessError("for must have a pattern, `in`, and an iterator expression")
            pattern = prefix[:in_index]
            iterable = self.sequence(prefix[in_index + 1:], loops)
            iterator = self.fresh_identifier("iterator")
            next_condition = [
                tok("if"), tok("let"), tok("Some"), Group("(", ")", pattern), tok("="),
                tok(iterator), tok("."), tok("next"), Group("(", ")", []),
                Group("{", "}", processed_body),
                tok("else"),
                Group("{", "}", [tok("break"), tok(label), *parse_fragment("()"), tok(";")]),
            ]
            wrapped_body = Group("{", "}", [
                tok(continue_label), tok(":"), Group("{", "}", next_condition),
            ])
            declaration = [
                tok("let"), tok("mut"), tok(iterator), tok("="), tok("IntoIterator"),
                tok("::"), tok("into_iter"), Group("(", ")", iterable), tok(";"),
            ]
            replacement = [*declaration, tok(label), tok(":"), tok("loop"), wrapped_body]
        else:
            wrapped_body = Group("{", "}", [tok(continue_label), tok(":"), Group("{", "}", processed_body)])
            replacement = [tok(label), tok(":"), tok("loop"), *prefix, wrapped_body]
        return replacement, body_index + 1

    def transform_if(
        self,
        nodes: Sequence[Node],
        start: int,
        loops: list[dict[str, str]],
    ) -> tuple[list[Node], int, bool]:
        brace_index = next(
            (index for index in range(start + 1, len(nodes)) if isinstance(nodes[index], Group) and nodes[index].opening == "{"),
            None,
        )
        if brace_index is None:
            raise PreprocessError("if has no body")
        condition = self.sequence(nodes[start + 1:brace_index], loops)
        then_group = nodes[brace_index]
        assert isinstance(then_group, Group)
        then_items = self.sequence(then_group.items, loops)
        then = Group("{", "}", then_items)

        cursor = brace_index + 1
        else_nodes: list[Node]
        else_value = False
        if cursor < len(nodes) and is_token(nodes[cursor], "else"):
            cursor += 1
            if cursor < len(nodes) and is_token(nodes[cursor], "if"):
                nested, cursor, else_value = self.transform_if(nodes, cursor, loops)
                else_nodes = nested
            elif cursor < len(nodes) and isinstance(nodes[cursor], Group) and nodes[cursor].opening == "{":
                source_else = nodes[cursor]
                assert isinstance(source_else, Group)
                else_items = self.sequence(source_else.items, loops)
                else_nodes = [Group("{", "}", else_items)]
                cursor += 1
            else:
                raise PreprocessError("else has no if or block")
        else:
            else_nodes = [Group("{", "}", [])]

        then_value = final_expression(then.items) is not None
        if not else_value:
            if len(else_nodes) == 1 and isinstance(else_nodes[0], Group):
                else_value = final_expression(else_nodes[0].items) is not None
            else:
                else_value = bool(else_nodes) and not is_token(else_nodes[-1], ";")
        has_value = then_value or else_value

        if has_value:
            label = self.fresh("l")
            then = self.break_final_value(then, label)
            if len(else_nodes) == 1 and isinstance(else_nodes[0], Group):
                else_nodes = [self.break_final_value(else_nodes[0], label)]
            elif else_nodes:
                else_group = Group("{", "}", else_nodes)
                else_nodes = [self.break_final_value(else_group, label)]
            inner = [tok("if"), *condition, then, tok("else"), *else_nodes]
            replacement = [tok(label), tok(":"), Group("{", "}", inner)]
        else:
            replacement = [tok("if"), *condition, then, tok("else"), *else_nodes]
        return replacement, cursor, has_value

    def break_final_value(self, group: Group, label: str) -> Group:
        split = final_expression(group.items)
        if split is None:
            return group
        statements, expression = split
        return Group("{", "}", [*statements, tok("break"), tok(label), *expression, tok(";")])

    def transform_match(self, nodes: Sequence[Node], start: int, loops: list[dict[str, str]]) -> tuple[list[Node], int]:
        arm_group_index = next(
            (index for index in range(start + 1, len(nodes)) if isinstance(nodes[index], Group) and nodes[index].opening == "{"),
            None,
        )
        if arm_group_index is None:
            raise PreprocessError("match has no arm block")
        scrutinee = self.sequence(nodes[start + 1:arm_group_index], loops)
        arm_group = nodes[arm_group_index]
        assert isinstance(arm_group, Group)
        arms = split_match_arms(arm_group.items)
        parsed_arms: list[tuple[list[Node], list[Node], list[Node] | None]] = []
        for arm in arms:
            arrow = next((index for index, node in enumerate(arm) if is_token(node, "=>")), None)
            if arrow is None:
                raise PreprocessError("match arm has no =>")
            pattern_and_guard = arm[:arrow]
            body = arm[arrow + 1:]
            if body and is_token(body[-1], ","):
                body = body[:-1]
            if not body:
                raise PreprocessError("match arm has no body")
            guard_index = next((index for index, node in enumerate(pattern_and_guard) if is_token(node, "if")), None)
            if guard_index is None:
                pattern = pattern_and_guard
                guard = None
            else:
                pattern = pattern_and_guard[:guard_index]
                guard = self.sequence(pattern_and_guard[guard_index + 1:], loops)
            if len(body) == 1 and isinstance(body[0], Group) and body[0].opening == "{":
                original_body = body[0]
                assert isinstance(original_body, Group)
                body_nodes = self.sequence(original_body.items, loops)
            else:
                body_nodes = self.sequence(body, loops)
            parsed_arms.append((pattern, body_nodes, guard))

        label = self.fresh("l")
        temporary = self.fresh_identifier("match_value")
        chain = self.match_chain(parsed_arms, temporary, label)
        body = [tok("let"), tok(temporary), tok("="), *scrutinee, tok(";"), *chain]
        return [tok(label), tok(":"), Group("{", "}", body)], arm_group_index + 1

    def match_chain(
        self,
        arms: Sequence[tuple[list[Node], list[Node], list[Node] | None]],
        temporary: str,
        label: str,
    ) -> list[Node]:
        if not arms:
            return parse_fragment("unreachable!()")
        pattern, body_nodes, guard = arms[0]
        body_group = Group("{", "}", body_nodes)
        split = final_expression(body_nodes)
        if split is not None:
            statements, expression = split
            body_group = Group("{", "}", [*statements, tok("break"), tok(label), *expression, tok(";")])
        rest = self.match_chain(arms[1:], temporary, label)
        if guard is not None:
            guarded = [tok("if"), *guard, Group("{", "}", body_group.items), tok("else"), Group("{", "}", rest)]
            then = Group("{", "}", guarded)
        else:
            then = body_group
        condition = [tok("if"), tok("let"), *pattern, tok("="), tok(temporary), then, tok("else"), Group("{", "}", rest)]
        return condition

    def transform_break(self, nodes: Sequence[Node], start: int, loops: list[dict[str, str]]) -> tuple[list[Node], int]:
        end = self.until_semicolon_or_end(nodes, start)
        contents = list(nodes[start + 1:end])
        if contents and is_token(contents[-1], ";"):
            contents.pop()
        label: str | None = None
        if contents and isinstance(contents[0], Token) and contents[0].text.startswith("'"):
            label = contents.pop(0).text
        if label is None:
            if not loops:
                raise PreprocessError("unlabeled break is outside a loop")
            label = loops[-1]["label"]
        expression = self.sequence(contents, loops) if contents else [tok("(")]
        if not contents:
            expression = parse_fragment("()")
        return [tok("break"), tok(label), *expression, tok(";")], end

    def transform_continue(self, nodes: Sequence[Node], start: int, loops: list[dict[str, str]]) -> tuple[list[Node], int]:
        end = self.until_semicolon_or_end(nodes, start)
        contents = list(nodes[start + 1:end])
        if contents and is_token(contents[-1], ";"):
            contents.pop()
        label = contents[0].text if contents and isinstance(contents[0], Token) and contents[0].text.startswith("'") else None
        target = next((loop for loop in reversed(loops) if label is None or loop["label"] == label), None)
        if target is None:
            raise PreprocessError("continue does not target an enclosing loop")
        return [tok("break"), tok(target["continue"]), *parse_fragment("()"), tok(";")], end

    @staticmethod
    def is_function_body_hint(nodes: Sequence[Node], index: int) -> bool:
        return Preprocessor.is_function_body(nodes, index)

    def wrap_value_block(self, group: Group) -> list[Node]:
        split = final_expression(group.items)
        if split is None:
            return [group]
        statements, expression = split
        label = self.fresh("l")
        body = Group("{", "}", [*statements, tok("break"), tok(label), *expression, tok(";")])
        return [tok(label), tok(":"), body]


def split_top_level_commas(nodes: Sequence[Node]) -> list[list[Node]]:
    return split_top_level(nodes, ",")


def split_match_arms(nodes: Sequence[Node]) -> list[list[Node]]:
    """Split arms, including Rust's optional comma after block bodies."""
    arms: list[list[Node]] = []
    start = 0
    while start < len(nodes):
        arrow = next((index for index in range(start, len(nodes)) if is_token(nodes[index], "=>")), None)
        if arrow is None:
            if nodes[start:]:
                raise PreprocessError("match arm has no =>")
            break
        body_start = arrow + 1
        if body_start >= len(nodes):
            raise PreprocessError("match arm has no body")
        if isinstance(nodes[body_start], Group) and nodes[body_start].opening == "{":
            end = body_start + 1
            if end < len(nodes) and is_token(nodes[end], ","):
                end += 1
            arms.append(list(nodes[start:end]))
            start = end
            continue
        comma = next((index for index in range(body_start, len(nodes)) if is_token(nodes[index], ",")), None)
        end = len(nodes) if comma is None else comma + 1
        arms.append(list(nodes[start:end]))
        start = end
    return arms


def run_hir_export(project_root: Path, source: Path, output: Path) -> None:
    key_args = {
        "stdout": False,
        "output_file": str(output),
        "pretty_print": True,
    }
    environment = os.environ.copy()
    environment["KEY_ARGS"] = json.dumps(key_args, separators=(",", ":"))
    environment["CARGO_PRIMARY_PACKAGE"] = "1"
    command = [
        "cargo", "run", "-p", "cargo-key", "--bin", "key-rustc", "--",
        "rustc", "--crate-type", "lib", "--edition", "2024", str(source),
    ]
    completed = subprocess.run(command, cwd=project_root, env=environment, check=False)
    if completed.returncode:
        raise RuntimeError(f"HIR export failed with exit code {completed.returncode}")


def format_rust(source: str, path: Path) -> str:
    """Use rustfmt when available, but retain the generated source on failure."""
    completed = subprocess.run(
        ["rustfmt", "--edition", "2024", "--emit", "stdout"],
        input=source,
        text=True,
        capture_output=True,
        check=False,
        cwd=path.parent,
    )
    if completed.returncode == 0 and completed.stdout.strip():
        return completed.stdout
    if completed.stderr:
        print(f"warning: rustfmt could not format {path.name}: {completed.stderr.strip()}", file=sys.stderr)
    return source


def preprocess(source: Path, clean: Path) -> None:
    tokens = group_tokens(lex(source.read_text(encoding="utf-8")))
    transformed = Preprocessor().process(tokens)
    rendered = render_nodes(transformed) + "\n"
    clean.write_text(format_rust(rendered, clean), encoding="utf-8")


def translate_hir(hir: Path, output: Path) -> None:
    data = json.loads(hir.read_text(encoding="utf-8"))
    output.write_text(RustWriter(repeat_language=True).crate(data), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Rust source file, for example control_flow_demo_3.rs")
    args = parser.parse_args()
    source = args.input.resolve()
    if not source.is_file():
        parser.error(f"input file does not exist: {source}")
    clean = source.with_name(source.stem + "_clean.rs")
    hir = clean.with_suffix(".json")
    repeat = clean.with_suffix(".txt")
    project_root = Path(__file__).resolve().parent
    try:
        preprocess(source, clean)
        print(f"Wrote {clean}")
        run_hir_export(project_root, clean, hir)
        print(f"Wrote {hir}")
        translate_hir(hir, repeat)
        print(f"Wrote {repeat}")
        return 0
    except (OSError, json.JSONDecodeError, PreprocessError, RuntimeError, KeyError, TypeError, ValueError) as exc:
        print(f"translate_rust.py: error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
