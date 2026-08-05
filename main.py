"""Translate one HIR json file into RepeatRust."""

from __future__ import annotations

import json
import sys
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from repeat_writer import RustWriter


def translate(hir_file: Path, output: Path) -> None:
    """Load HIR and write the RepeatRust result."""
    data = json.loads(hir_file.read_text(encoding="utf-8"))
    output.write_text(RustWriter().crate(data), encoding="utf-8")


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print("usage: python main.py input.json [output.txt]")
        return 1

    hir_file = Path(sys.argv[1])
    output = Path(sys.argv[2]) if len(sys.argv) == 3 else hir_file.with_suffix(".txt")
    translate(hir_file, output)
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
