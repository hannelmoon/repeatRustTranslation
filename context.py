"""Mutable state shared by one HIR-to-RepeatRust translation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class TranslationContext:
    """State that must be shared while recursively translating one crate."""

    indent: str = "    "
    mutable_bindings: set[str] = field(default_factory=set)
    binding_types: dict[str, str] = field(default_factory=dict)
    accumulators: dict[str, tuple[str, set[str]]] = field(default_factory=dict)
    nested_accumulators: dict[str, dict[str, Any]] = field(default_factory=dict)
    nested_seen: dict[str, int] = field(default_factory=dict)
    type_map: dict[tuple[int, int], dict[str, Any]] = field(default_factory=dict)
    functions: dict[str, dict[str, Any]] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)
    temporary_results: set[str] = field(default_factory=set)
    control_stack: list[dict[str, Any]] = field(default_factory=list)
    helper_names: set[str] = field(default_factory=set)
    level: int = 0

    def fresh(self, stem: str) -> str:
        # The number is only for generated helper variables.
        number = self.counters.get(stem, 0) + 1
        self.counters[stem] = number
        return f"\\{stem}{number}"
