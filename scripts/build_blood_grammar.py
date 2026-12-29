"""Build the Blood grammar as a `tree_sitter_blood` module, for working on the
Blood adapter until `tree-sitter-language-pack` ships the grammar.

Usage:
    .venv/bin/python scripts/build_blood_grammar.py DIR
    PYTHONPATH=DIR .venv/bin/pytest tests/test_blood.py
    PYTHONPATH=DIR .venv/bin/aihealth scan PATH

Fetches the grammar in the Blood repo at a pinned release and generates its
parser with a pinned tree-sitter CLI, whose download is checked against a
checksum. Needs git, curl, Node, a C compiler and network access. Nothing is
installed: Blood is supported only while DIR is on PYTHONPATH.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = "https://github.com/anomalyco/blood"
GRAMMAR = "editors/tree-sitter"
# release v0.0.26, which scores were calibrated on. The generated mirror
# (anomalyco/tree-sitter-blood) is older and fails on more files.
COMMIT = "5e39bf1df33b6f948a10ad29dc8060682bf0233d"

# the CLI version Blood's own workflow generates the parser with
CLI = "https://github.com/tree-sitter/tree-sitter/releases/download/v0.25.3/tree-sitter-{}.gz"
# linux-x64 is the checksum Blood pins; the others were computed on 2026-12-29
CLI_SHA256 = {
    "linux-arm64": "ead1d0bdb0d8daeb1b27833635790bc673403e53fb80b4f61c9b3db7bd446151",
    "linux-x64": "ad69bfbd54f9ebba1387bf0e7c2683896a5968f2f78768380af70f0c4dd8ceab",
    "macos-arm64": "b914b20b5e6e706e571600476cf27c3bfe57aa3e431ccc944ec52b6c47766e9f",
    "macos-x64": "bbfdbc2f260e88f70d540431f04c7ce2b55c8fe7067aedc324abfb05095f8526",
}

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


def cli_platform() -> str:
    system = {"Darwin": "macos", "Linux": "linux"}.get(platform.system(), platform.system())
    arch = {"x86_64": "x64", "aarch64": "arm64"}.get(platform.machine(), platform.machine())
    return f"{system}-{arch}"


def download_cli(target: Path) -> None:
    name = cli_platform()
    if name not in CLI_SHA256:
        sys.exit(f"no pinned tree-sitter CLI for {name}")
    curl = ["curl", "-fsSL", "--proto", "=https", "--max-time", "60", "--retry", "3"]
    archive = subprocess.run([*curl, CLI.format(name)], check=True, stdout=subprocess.PIPE).stdout
    if hashlib.sha256(archive).hexdigest() != CLI_SHA256[name]:
        sys.exit(f"the tree-sitter CLI for {name} doesn't match its pinned checksum")
    target.write_bytes(gzip.decompress(archive))
    target.chmod(0o755)


def fetch_grammar(checkout: Path) -> Path:
    """Only the grammar's directory: the whole repo is over 200 MB."""
    git = ["git", "-C", str(checkout)]
    fetch = ["fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", COMMIT]
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    subprocess.run([*git, "remote", "add", "origin", REPO], check=True)
    subprocess.run([*git, "sparse-checkout", "set", GRAMMAR], check=True)
    subprocess.run([*git, *fetch], check=True)
    subprocess.run([*git, "checkout", "-q", "FETCH_HEAD"], check=True)
    return checkout / GRAMMAR


def build(out: Path) -> Path:
    package = out / "tree_sitter_blood"
    package.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        cli = Path(tmp) / "tree-sitter"
        download_cli(cli)
        grammar = fetch_grammar(Path(tmp) / "blood")
        subprocess.run([str(cli), "generate", "--abi", "15"], cwd=grammar, check=True)
        src = grammar / "src"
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
