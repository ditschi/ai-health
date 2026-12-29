"""Where grammars come from: `tree-sitter-language-pack`, or for a grammar it
doesn't ship yet a separately installed Python module that exposes
`language()`, as tree-sitter's own Python bindings do."""

from __future__ import annotations

from importlib import import_module
from importlib.util import find_spec

from tree_sitter import Language, Parser
from tree_sitter_language_pack import available_languages, get_parser

# grammar name -> module to use while the pack lacks it
_MODULES = {"blood": "tree_sitter_blood"}


def is_available(grammar: str) -> bool:
    """Can `load_parser` load this grammar in this installation?"""
    if grammar in available_languages():
        return True
    module = _MODULES.get(grammar)
    return module is not None and find_spec(module) is not None


def load_parser(grammar: str) -> Parser:
    if grammar in _MODULES and grammar not in available_languages():
        return Parser(Language(import_module(_MODULES[grammar]).language()))
    return get_parser(grammar)
