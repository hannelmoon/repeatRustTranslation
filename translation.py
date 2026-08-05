"""Values returned by the recursive RepeatRust translation."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Translation:
    """The two parts of ``tr`` plus an optional expression value.

    ``statements`` is the tr1 part. ``declarations`` is the tr2 part. A
    control-flow expression also returns ``value`` when its caller needs the
    expression's result variable.
    """

    statements: list[str] = field(default_factory=list)
    declarations: list[str] = field(default_factory=list)
    value: str | None = None

    @classmethod
    def statement(cls, *lines: str) -> "Translation":
        statements: list[str] = []
        for line in lines:
            if line:
                statements.extend(line.splitlines())
        return cls(statements=statements)

    def then(self, other: "Translation") -> "Translation":
        """Concatenate two recursive translations in source order."""
        return Translation(
            statements=self.statements + other.statements,
            declarations=self.declarations + other.declarations,
            value=other.value,
        )
