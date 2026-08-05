"""Small helper for making HIR json from an already cleaned Rust file."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parent.parent


def make_hir(source: Path, output: Path) -> None:
    """Run the local key-rustc wrapper and save its HIR output."""
    environment = os.environ.copy()
    environment["KEY_ARGS"] = json.dumps(
        {"stdout": False, "output_file": str(output.resolve()), "pretty_print": True},
        separators=(",", ":"),
    )
    environment["CARGO_PRIMARY_PACKAGE"] = "1"

    command = [
        "cargo", "run", "-p", "cargo-key", "--bin", "key-rustc", "--",
        "rustc", "--crate-type", "lib", "--edition", "2024", str(source.resolve()),
    ]
    subprocess.run(command, cwd=REPOSITORY_ROOT, env=environment, check=True)


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print("usage: python generate_hir.py input_clean.rs [output.json]")
        return 1

    source = Path(sys.argv[1])
    output = Path(sys.argv[2]) if len(sys.argv) == 3 else source.with_suffix(".json")
    make_hir(source, output)
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
