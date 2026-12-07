"""Run all Python and Chrome extension unit tests."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.test_js_snippets import find_node  # noqa: E402


def run_python_tests() -> int:
    print("=== Python unit tests ===")
    cmd = [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "unittest",
        "discover",
        "-s",
        "tests",
        "-p",
        "test_*.py",
        "-v",
    ]
    return subprocess.run(cmd, cwd=ROOT, check=False).returncode


def run_js_tests() -> int:
    print("\n=== Extension JS unit tests ===")
    node = find_node()
    if not node:
        print("ERROR: node binary not found; cannot run extension JS tests.", file=sys.stderr)
        return 1
    test_files = sorted((ROOT / "extension" / "tests").glob("*.test.js"))
    if not test_files:
        print("ERROR: no *.test.js files found under extension/tests.", file=sys.stderr)
        return 1
    cmd = [node, "--test", *(str(path) for path in test_files)]
    return subprocess.run(cmd, cwd=ROOT, check=False).returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--python-only", action="store_true", help="only run Python unit tests")
    group.add_argument("--js-only", action="store_true", help="only run extension JS unit tests")
    args = parser.parse_args(argv)

    failures: list[str] = []
    if not args.js_only and run_python_tests() != 0:
        failures.append("Python")
    if not args.python_only and run_js_tests() != 0:
        failures.append("Extension JS")

    print()
    if failures:
        print(f"FAILED: {', '.join(failures)}")
        return 1
    print("ALL TEST SUITES PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
