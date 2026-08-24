"""Rust source preprocessor used before HIR generation."""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

# A few small token classes are kept here so this file can run by itself.
@dataclass
class Token:
    text: str


@dataclass
class Group:
    opening: str
    closing: str
    items: list["Node"]


Node = Token | Group


def tok(text: str) -> Token:
    return Token(text)


def is_token(node: Node, text: str | None = None) -> bool:
    return isinstance(node, Token) and (text is None or node.text == text)


def token_text(node: Node) -> str | None:
    return node.text if isinstance(node, Token) else None


def clone_group(group: Group, items: list[Node]) -> Group:
    return Group(group.opening, group.closing, items)

# Tokenizing and grouping Rust is enough for the transformations below.
MULTI_PUNCT = (
    "...", "..=", "<<=", ">>=", "=>", "->", "::", "&&", "||", "==", "!=", "<=", ">=",
    "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<", ">>",
)
OPENERS = {"(": ")", "[": "]", "{": "}"}
CLOSERS = set(OPENERS.values())


class RustSyntax:
    """Small token and delimiter utility used by the source preprocessor."""

    def tokenize(self, source: str) -> list[Token]:
        return lex(source)

    def group(self, tokens: Sequence[Token]) -> list[Node]:
        return group_tokens(tokens)

    def parse_fragment(self, source: str) -> list[Node]:
        return self.group(self.tokenize(source))

    def render(self, nodes: Iterable[Node]) -> str:
        return render_nodes(nodes)


def parse_fragment(source: str) -> list[Node]:
    return group_tokens(lex(source))


def lex(source: str) -> list[Token]:
    """Lex enough Rust to preserve literals and delimiter structure."""
    result: list[Token] = []
    index = 0
    while index < len(source):
        char = source[index]
        if char.isspace():
            index += 1
            continue
        if source.startswith("//", index):
            end = source.find("\n", index + 2)
            index = len(source) if end < 0 else end
            continue
        if source.startswith("/*", index):
            index = skip_block_comment(source, index)
            continue

        raw = re.match(r"r(#+)?\"", source[index:])
        if raw:
            hashes = raw.group(1) or ""
            start = index
            index += len(raw.group(0))
            terminator = '"' + hashes
            end = source.find(terminator, index)
            if end < 0:
                raise ValueError("unterminated raw string literal")
            index = end + len(terminator)
            result.append(Token(source[start:index]))
            continue

        if char in {'"', "'"}:
            result.append(read_quoted(source, index))
            index += len(result[-1].text)
            continue

        identifier = re.match(r"[A-Za-z_][A-Za-z0-9_]*", source[index:])
        if identifier:
            result.append(Token(identifier.group(0)))
            index += len(identifier.group(0))
            continue

        number = re.match(r"(?:[0-9][A-Za-z0-9_]*(?:\.[0-9A-Za-z_]+)?)", source[index:])
        if number:
            result.append(Token(number.group(0)))
            index += len(number.group(0))
            continue

        punct = next((value for value in MULTI_PUNCT if source.startswith(value, index)), None)
        if punct:
            result.append(Token(punct))
            index += len(punct)
        else:
            result.append(Token(char))
            index += 1
    return result


def skip_block_comment(source: str, index: int) -> int:
    depth = 1
    index += 2
    while index < len(source) and depth:
        if source.startswith("/*", index):
            depth += 1
            index += 2
        elif source.startswith("*/", index):
            depth -= 1
            index += 2
        else:
            index += 1
    if depth:
        raise ValueError("unterminated block comment")
    return index


def read_quoted(source: str, index: int) -> Token:
    if source[index] == "'" and index + 1 < len(source) and (
        source[index + 1].isalpha() or source[index + 1] == "_"
    ):
        match = re.match(r"'[A-Za-z_][A-Za-z0-9_]*", source[index:])
        assert match
        end = index + len(match.group(0))
        if end >= len(source) or source[end] != "'":
            return Token(match.group(0))

    quote = source[index]
    end = index + 1
    while end < len(source):
        if source[end] == "\\":
            end += 2
        elif source[end] == quote:
            return Token(source[index:end + 1])
        else:
            end += 1
    raise ValueError("unterminated string or character literal")


def group_tokens(tokens: Sequence[Token]) -> list[Node]:
    def parse(index: int, closing: str | None) -> tuple[list[Node], int]:
        nodes: list[Node] = []
        while index < len(tokens):
            current = tokens[index].text
            if current in CLOSERS:
                if current != closing:
                    raise ValueError(f"unexpected closing delimiter {current!r}")
                return nodes, index + 1
            if current in OPENERS:
                items, index = parse(index + 1, OPENERS[current])
                nodes.append(Group(current, OPENERS[current], items))
            else:
                nodes.append(tokens[index])
                index += 1
        if closing is not None:
            raise ValueError(f"missing closing delimiter {closing!r}")
        return nodes, index

    nodes, end = parse(0, None)
    if end != len(tokens):
        raise ValueError("could not consume all tokens")
    return nodes


def render_nodes(nodes: Iterable[Node]) -> str:
    """Render a compact token stream; rustfmt supplies final layout."""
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
        elif text in {".", "?", ")", "]"}:
            add(text)
        elif text in {
            "=", "==", "!=", "<", ">", "<=", ">=", "+", "-", "*", "/", "%",
            "&&", "||", "=>", "->", "|", "&", "^", "<<", ">>",
            "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>=",
        }:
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


def final_expression(nodes: Sequence[Node]) -> tuple[list[Node], list[Node]] | None:
    """Return statements and the final expression when a sequence has one."""
    if not nodes or is_token(nodes[-1], ";"):
        return None
    last_semicolon = max(
        (index for index, node in enumerate(nodes) if is_token(node, ";")),
        default=-1,
    )
    expression = list(nodes[last_semicolon + 1:])
    return (list(nodes[:last_semicolon + 1]), expression) if expression else None

# The actual source transformations.
class Preprocessor:
    """Normalize the Rust control-flow forms understood by the translator."""

    def __init__(self) -> None:
        self.counters: dict[str, int] = {}
        self.used_labels: set[str] = set()

    def process(self, nodes: list[Node]) -> list[Node]:
        self.counters.clear()
        self.used_labels.clear()
        self.collect_labels(nodes)
        return self.expand_compound_assignments(self.sequence(nodes, []))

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

    def expand_compound_assignments(self, nodes: Sequence[Node]) -> list[Node]:
        """Turn ``x += y`` and its variants into ordinary assignments."""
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
                raise ValueError(f"incomplete compound assignment {operator}")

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
                        result.extend(self.wrap_value_block(current))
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
        for node in reversed(nodes[max(0, index - 6):index]):
            text = token_text(node)
            if text == "macro_rules":
                return True
            if text in {";", "}"}:
                break
        return False

    @staticmethod
    def is_function_body(nodes: Sequence[Node], index: int) -> bool:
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
            raise ValueError(f"{keyword} has no body")
        prefix = list(nodes[keyword_index + 1:body_index])
        body = nodes[body_index]
        assert isinstance(body, Group)

        label = label or self.fresh("l")
        self.used_labels.add(label)
        loop_info = {"label": label, "continue": self.fresh("l")}
        processed_body = self.sequence(body.items, loops + [loop_info])

        if keyword == "while":
            condition = self.sequence(prefix, loops)
            iteration = [
                tok("if"), *condition,
                Group("{", "}", processed_body),
                tok("else"),
                Group("{", "}", [tok("break"), tok(label), *parse_fragment("()"), tok(";")]),
            ]
            wrapped_body = Group("{", "}", [tok(loop_info["continue"]), tok(":"), Group("{", "}", iteration)])
            replacement = [tok(label), tok(":"), tok("loop"), wrapped_body]
        elif keyword == "for":
            in_index = next((index for index, node in enumerate(prefix) if is_token(node, "in")), None)
            if in_index is None or in_index == 0 or in_index == len(prefix) - 1:
                raise ValueError("for must have a pattern, `in`, and an iterator expression")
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
            wrapped_body = Group("{", "}", [tok(loop_info["continue"]), tok(":"), Group("{", "}", next_condition)])
            declaration = [
                tok("let"), tok("mut"), tok(iterator), tok("="), tok("IntoIterator"), tok("::"),
                tok("into_iter"), Group("(", ")", iterable), tok(";"),
            ]
            replacement = [*declaration, tok(label), tok(":"), tok("loop"), wrapped_body]
        else:
            wrapped_body = Group("{", "}", [tok(loop_info["continue"]), tok(":"), Group("{", "}", processed_body)])
            replacement = [tok(label), tok(":"), tok("loop"), *prefix, wrapped_body]
        return replacement, body_index + 1

    def transform_if(self, nodes: Sequence[Node], start: int, loops: list[dict[str, str]]) -> tuple[list[Node], int, bool]:
        brace_index = next(
            (index for index in range(start + 1, len(nodes)) if isinstance(nodes[index], Group) and nodes[index].opening == "{"),
            None,
        )
        if brace_index is None:
            raise ValueError("if has no body")
        condition = self.sequence(nodes[start + 1:brace_index], loops)
        then_group = nodes[brace_index]
        assert isinstance(then_group, Group)
        then = Group("{", "}", self.sequence(then_group.items, loops))

        cursor = brace_index + 1
        else_value = False
        if cursor < len(nodes) and is_token(nodes[cursor], "else"):
            cursor += 1
            if cursor < len(nodes) and is_token(nodes[cursor], "if"):
                else_nodes, cursor, else_value = self.transform_if(nodes, cursor, loops)
            elif cursor < len(nodes) and isinstance(nodes[cursor], Group) and nodes[cursor].opening == "{":
                source_else = nodes[cursor]
                else_nodes = [Group("{", "}", self.sequence(source_else.items, loops))]
                cursor += 1
            else:
                raise ValueError("else has no if or block")
        else:
            else_nodes = [Group("{", "}", [])]

        then_value = final_expression(then.items) is not None
        if not else_value:
            if len(else_nodes) == 1 and isinstance(else_nodes[0], Group):
                else_value = final_expression(else_nodes[0].items) is not None
            else:
                else_value = bool(else_nodes) and not is_token(else_nodes[-1], ";")
        has_value = then_value or else_value
        if not has_value:
            return [tok("if"), *condition, then, tok("else"), *else_nodes], cursor, False

        label = self.fresh("l")
        then = self.break_final_value(then, label)
        if len(else_nodes) == 1 and isinstance(else_nodes[0], Group):
            else_nodes = [self.break_final_value(else_nodes[0], label)]
        elif else_nodes:
            else_nodes = [self.break_final_value(Group("{", "}", else_nodes), label)]
        inner = [tok("if"), *condition, then, tok("else"), *else_nodes]
        return [tok(label), tok(":"), Group("{", "}", inner)], cursor, True

    @staticmethod
    def break_final_value(group: Group, label: str) -> Group:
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
            raise ValueError("match has no arm block")
        scrutinee = self.sequence(nodes[start + 1:arm_group_index], loops)
        arm_group = nodes[arm_group_index]
        assert isinstance(arm_group, Group)
        parsed_arms: list[tuple[list[Node], list[Node], list[Node] | None]] = []
        for arm in split_match_arms(arm_group.items):
            arrow = next((index for index, node in enumerate(arm) if is_token(node, "=>")), None)
            if arrow is None:
                raise ValueError("match arm has no =>")
            pattern_and_guard = arm[:arrow]
            body = arm[arrow + 1:]
            if body and is_token(body[-1], ","):
                body = body[:-1]
            if not body:
                raise ValueError("match arm has no body")
            guard_index = next((index for index, node in enumerate(pattern_and_guard) if is_token(node, "if")), None)
            pattern = pattern_and_guard if guard_index is None else pattern_and_guard[:guard_index]
            guard = None if guard_index is None else self.sequence(pattern_and_guard[guard_index + 1:], loops)
            if len(body) == 1 and isinstance(body[0], Group) and body[0].opening == "{":
                body_nodes = self.sequence(body[0].items, loops)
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
            then = Group("{", "}", [tok("if"), *guard, Group("{", "}", body_group.items), tok("else"), Group("{", "}", rest)])
        else:
            then = body_group
        return [tok("if"), tok("let"), *pattern, tok("="), tok(temporary), then, tok("else"), Group("{", "}", rest)]

    def transform_break(self, nodes: Sequence[Node], start: int, loops: list[dict[str, str]]) -> tuple[list[Node], int]:
        end = self.until_semicolon_or_end(nodes, start)
        contents = list(nodes[start + 1:end])
        if contents and is_token(contents[-1], ";"):
            contents.pop()
        label = None
        if contents and isinstance(contents[0], Token) and contents[0].text.startswith("'"):
            label = contents.pop(0).text
        if label is None:
            if not loops:
                raise ValueError("unlabeled break is outside a loop")
            label = loops[-1]["label"]
        expression = self.sequence(contents, loops) if contents else parse_fragment("()")
        return [tok("break"), tok(label), *expression, tok(";")], end

    def transform_continue(self, nodes: Sequence[Node], start: int, loops: list[dict[str, str]]) -> tuple[list[Node], int]:
        end = self.until_semicolon_or_end(nodes, start)
        contents = list(nodes[start + 1:end])
        if contents and is_token(contents[-1], ";"):
            contents.pop()
        label = contents[0].text if contents and isinstance(contents[0], Token) and contents[0].text.startswith("'") else None
        target = next((loop for loop in reversed(loops) if label is None or loop["label"] == label), None)
        if target is None:
            raise ValueError("continue does not target an enclosing loop")
        return [tok("break"), tok(target["continue"]), *parse_fragment("()"), tok(";")], end

    def wrap_value_block(self, group: Group) -> list[Node]:
        split = final_expression(group.items)
        if split is None:
            return [group]
        statements, expression = split
        label = self.fresh("l")
        body = Group("{", "}", [*statements, tok("break"), tok(label), *expression, tok(";")])
        return [tok(label), tok(":"), body]


def split_match_arms(nodes: Sequence[Node]) -> list[list[Node]]:
    """Split match arms, including an optional comma after block bodies."""
    arms: list[list[Node]] = []
    start = 0
    while start < len(nodes):
        arrow = next((index for index in range(start, len(nodes)) if is_token(nodes[index], "=>")), None)
        if arrow is None:
            if nodes[start:]:
                raise ValueError("match arm has no =>")
            break
        body_start = arrow + 1
        if body_start >= len(nodes):
            raise ValueError("match arm has no body")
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

def preprocess_file(source: Path, output: Path) -> None:
    """Preprocess one Rust file."""
    syntax = RustSyntax()
    nodes = syntax.group(syntax.tokenize(source.read_text(encoding="utf-8")))
    transformed = Preprocessor().process(nodes)
    rendered = syntax.render(transformed) + "\n"

    # rustfmt is only for making the generated file easier to read.
    try:
        formatted = subprocess.run(
            ["rustfmt", "--edition", "2024", "--emit", "stdout"],
            input=rendered,
            text=True,
            capture_output=True,
            check=False,
        )
        if formatted.returncode == 0 and formatted.stdout.strip():
            rendered = formatted.stdout
    except OSError:
        pass

    output.write_text(rendered, encoding="utf-8")


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print("usage: python preprocessor.py input.rs [output_clean.rs]")
        return 1

    source = Path(sys.argv[1])
    output = Path(sys.argv[2]) if len(sys.argv) == 3 else source.with_name(source.stem + "_clean.rs")
    preprocess_file(source, output)
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

