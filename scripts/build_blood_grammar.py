"""Build the Blood grammar as a `tree_sitter_blood` module, for working on the
Blood adapter until `tree-sitter-language-pack` ships the grammar.

Usage:
    .venv/bin/python scripts/build_blood_grammar.py DIR
    PYTHONPATH=DIR .venv/bin/pytest tests/test_blood.py
    PYTHONPATH=DIR .venv/bin/aihealth scan PATH

Fetches the official generated parser at a pinned commit (needs git, a C
compiler and network access). Nothing is installed: Blood is supported only
while DIR is on PYTHONPATH.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import tempfile
from pathlib import Path

REPO = "https://github.com/anomalyco/tree-sitter-blood"
# the commit the language pack's main branch pins; scores were calibrated on it
COMMIT = "53868306130cb4039580b2d12bf9d57684f93ab8"

MODULE = '''\
"""Built by aihealth's scripts/build_blood_grammar.py from {repo}
at {commit}."""

import ctypes
from pathlib import Path

_parser = ctypes.CDLL(str(Path(__file__).with_name("blood.so"))).tree_sitter_blood
_parser.restype = ctypes.c_void_p
_capsule = ctypes.pythonapi.PyCapsule_New
_capsule.restype = ctypes.py_object
_capsule.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p)


def language():
    return _capsule(_parser(), b"tree_sitter.Language", None)
'''


def fetch(checkout: Path) -> None:
    git = ["git", "-C", str(checkout)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "fetch", "-q", "--depth", "1", REPO, COMMIT], check=True)
    subprocess.run([*git, "checkout", "-q", "FETCH_HEAD"], check=True)


def build(out: Path) -> Path:
    package = out / "tree_sitter_blood"
    package.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        fetch(Path(tmp))
        src = Path(tmp) / "src"
        sources = [str(src / "parser.c"), str(src / "scanner.c")]
        flags = ["-O1", "-shared", "-fPIC", "-I", str(src), "-o", str(package / "blood.so")]
        subprocess.run([os.environ.get("CC", "cc"), *flags, *sources], check=True)
    (package / "__init__.py").write_text(MODULE.format(repo=REPO, commit=COMMIT))
    return package


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("dir", type=Path, help="where to put the module")
    print(f"built {build(ap.parse_args().dir.resolve())}")


if __name__ == "__main__":
    main()
