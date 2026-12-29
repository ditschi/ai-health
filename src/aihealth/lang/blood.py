"""Blood adapter (tree-sitter `blood` grammar, github.com/anomalyco/blood).

Registered only when the grammar is installed (`lang/grammars.py`).

Grammar notes (see cards/parser-choice.md):
- `fn Line.total(l: Line)` is a method of `Line`: a `fn_item` with several
  `name` children. The type becomes a Class, as a Go receiver type does;
- an else-if is a bare `if_expr` child, a final else a block in field `else`;
- `let PAT = EXPR else { ... }` is scored like Swift `guard` (one IF);
- `{ x => ... }` is a `block` with a header, `|x| ...` a `closure`;
- parentheses are a one-element `tuple_expr` inside a `primary`;
- a trailing closure without parentheses (`xs.map { x => ... }`) parses as
  two statements. The closure is still counted.
"""

from __future__ import annotations

from typing import ClassVar

from tree_sitter import Node

from aihealth.lang.base import (
    ExtractionScope,
    LanguageAdapter,
    end_line,
    iter_nodes,
    short_label,
    split_top,
    start_line,
    text,
    type_leaves,
    type_of,
)
from aihealth.metrics import Role
from aihealth.model import Class, Function, Module, Param

# items whose body holds functions, with the Class kind they become
_CONTAINERS = {
    "impl_item": "impl",
    "trait_item": "trait",
    "service_item": "service",
    "layer_item": "layer",
}
_TYPE_ITEMS = ("struct_item", "enum_item", "type_item")
_CALLS = ("call_expr", "generic_call_expr")


def _names(node: Node) -> list[str]:
    """[`Line`, `total`] for `fn Line.total`."""
    return [text(n) for n in node.children_by_field_name("name") if n.is_named]


def _type_name(type_node: Node | None) -> str:
    """`Line` for `view shop.Line<T>`."""
    name = text(type_node).removeprefix("view ").split("<", 1)[0]
    return name.rsplit(".", 1)[-1].strip()


def _owner_type(fn: Node) -> str | None:
    """`Line` for `fn Line.total`; None for `fn total` and `fn text.trim`,
    whose prefix is a namespace."""
    names = _names(fn)
    return names[-2] if len(names) > 1 and names[-2][:1].isupper() else None


# --- parameters ---------------------------------------------------------------------


def _parameter_nodes(fn: Node) -> list[Node]:
    plist = fn.child_by_field_name("parameters")
    return [p for p in plist.named_children if p.type == "parameter"] if plist is not None else []


def _receiver(fn: Node) -> str | None:
    """The first parameter's name if callers write it before the dot: `self`,
    or a parameter of the type the function is defined on."""
    first = next(iter(_parameter_nodes(fn)), None)
    if first is None:
        return None
    name = text(first.child_by_field_name("name"))
    is_owner = _type_name(first.child_by_field_name("type")) == _owner_type(fn)
    return name if is_owner or name == "self" else None


def _param(node: Node) -> Param:
    has_default = node.child_by_field_name("default") is not None
    return Param(
        name=text(node.child_by_field_name("name")),
        type_text=text(node.child_by_field_name("type")),
        named=has_default,  # callers leave it out or name it, as in Kotlin
        optional=has_default,
        variadic=node.children[0].type == "...",
    )


def _params(fn: Node) -> list[Param]:
    """Parameters inside the call's parentheses."""
    nodes = _parameter_nodes(fn)
    return [_param(p) for p in (nodes[1:] if _receiver(fn) else nodes)]


# --- roles that depend on context -------------------------------------------------------


def _binary_role(node: Node) -> Role | None:
    is_bool = any(c.type in ("&&", "||") for c in node.children)
    return Role.BOOL_EXPR if is_bool else None


def _let_role(node: Node) -> Role | None:
    return Role.IF if node.child_by_field_name("otherwise") is not None else None


def _arm_role(node: Node) -> Role | None:
    is_default = text(node.child_by_field_name("pattern")) in ("_", "")
    return None if is_default and node.child_by_field_name("guard") is None else Role.CASE


def _block_role(node: Node) -> Role | None:
    """`{ x => .. }`, `{ (x) -> T => .. }` and the block of `retry() { .. }`
    are closures; other blocks add nothing."""
    header = node.children[1].type if node.child_count > 1 else ""
    is_closure = header in ("block_params", "=>", "(") or type_of(node.parent) == "call_block_expr"
    return Role.LAMBDA if is_closure else None


_CONTEXT_ROLES = {
    "binary_expr": _binary_role,
    "let_statement": _let_role,
    "match_arm": _arm_role,
    "block": _block_role,
}


# --- types ----------------------------------------------------------------------------


def _type_leaves(t: str) -> list[str]:
    """Innermost type names: `view [Order]` -> [Order], `Map<str, u64>` ->
    [str, u64], `std.Vec<shop.Line>` -> [Line]; none for closures and tuples."""
    t = t.strip().removeprefix("view ").removeprefix("dyn ").strip()
    if t.startswith(("(", "|", "fn", "$")) or "->" in t:
        return []
    if t.startswith("["):
        return _type_leaves(split_top(t[1:-1], ";", "[", "]")[0])
    leaves = type_leaves(t, "<", ">")
    if leaves == [t]:
        return [t.rsplit(".", 1)[-1]]
    return [x for leaf in leaves for x in _type_leaves(leaf)]


# --- member references -------------------------------------------------------------------


def _member_of(node: Node, receiver: str) -> str | None:
    """`qty` for `l.qty`, `l.qty.x` or `l.qty()` when ``receiver`` is `l`."""
    if node.type == "path":
        segments = [text(s) for s in node.named_children if s.type == "path_segment"]
        return segments[1] if len(segments) > 1 and segments[0] == receiver else None
    if node.type == "member_expr" and text(node.child_by_field_name("object")) == receiver:
        return text(node.child_by_field_name("property"))
    return None


def _members(fn: Function) -> set[str]:
    receiver = _receiver(fn.body.parent)
    if receiver is None:
        return set()
    return {m for n in iter_nodes(fn.body) if (m := _member_of(n, receiver))}


class BloodAdapter(LanguageAdapter):
    language = "blood"
    extensions = (".blood",)
    comment_types = frozenset({"line_comment", "doc_comment"})
    roles: ClassVar[dict[str, Role]] = {
        "if_expr": Role.IF,
        "for_expr": Role.LOOP,
        "while_expr": Role.LOOP,
        "loop_expr": Role.LOOP,
        "match_expr": Role.SWITCH,
        "catch_arm": Role.CATCH,
        "closure": Role.LAMBDA,
        "fork_expr": Role.LAMBDA,
        "comprehension": Role.COMPREHENSION,
        "fn_item": Role.STOP,
    }
    bool_transparent = frozenset({"primary", "tuple_expr", "unary_expr"})
    primitive_types = frozenset(
        {
            *(f"{s}{n}" for s in "iu" for n in (8, 16, 32, 64)),
            *("f16", "f32", "f64", "str"),
            *("Vec", "Map", "Set", "OrderedMap", "Option", "buf"),
        }
    )
    literal_types = frozenset(
        {
            *("string", "raw_string", "block_string", "bytes_string", "c_string"),
            *("char", "number", "boolean"),
        }
    )

    # --- metric hooks --------------------------------------------------------------------

    def role(self, node: Node) -> Role | None:
        contextual = _CONTEXT_ROLES.get(node.type)
        return contextual(node) if contextual is not None else self.roles.get(node.type)

    def is_alternative(self, node: Node, index: int) -> bool:
        field = node.field_name_for_child(index)
        is_else_if = field is None and node.children[index].type == "if_expr"
        return node.type == "if_expr" and (is_else_if or field == "else")

    def bool_token(self, node: Node) -> str | None:
        return {"&&": "and", "||": "or"}.get(node.type)

    def is_recursive_call(self, node: Node, fn_name: str) -> bool:
        """`f(..)` in `fn f`; `Line.f(..)` or `l.f(..)` in `fn Line.f(l: Line)`."""
        if node.type not in _CALLS:
            return False
        owner, _, name = text(node.child_by_field_name("function")).rpartition(".")
        return name == fn_name and owner in _qualifiers(node)

    def unwrap_loop(self, stmt: Node) -> Node | None:
        if stmt.type == "statement" and stmt.named_child_count == 1:
            stmt = stmt.named_children[0]
        return super().unwrap_loop(stmt)

    # --- module/class smell hooks --------------------------------------------------------

    def base_types(self, type_text: str) -> list[str] | None:
        return _type_leaves(type_text) or None

    def member_refs(self, cls: Class) -> dict[str, set[str]]:
        """Fields and methods reached through the receiver. Traits, services
        and layers have no fields of their own to share."""
        if cls.kind not in ("type", "impl"):
            return {}
        return {fn.qualname: _members(fn) for fn in cls.methods}

    # --- extraction ---------------------------------------------------------------------

    def _extract(self, module: Module) -> None:
        scope = ExtractionScope(module)
        types = _TypeClasses(module)
        for node in module.root.named_children:
            if node.type == "fn_item":
                cls = types.owner_of(node)
                _add_function(scope.in_class(cls) if cls is not None else scope, node)
            elif node.type == "test_item":
                name = short_label(text(node.child_by_field_name("name")).strip('"'))
                _add_unit(scope, node, name, "test")
            elif node.type in _CONTAINERS:
                _add_container(scope, node)


def _qualifiers(call: Node) -> tuple[str, ...]:
    """What may precede the dot when the function around ``call`` calls itself."""
    fn = call.parent
    while fn is not None and fn.type != "fn_item":
        fn = fn.parent
    if fn is None:
        return ()
    names = (_owner_type(fn), _receiver(fn))
    return tuple(n for n in names if n) or ("",)


class _TypeClasses:
    """One Class per type that has `fn Type.method` functions in the module,
    spanning its declaration (if in this file) and its methods."""

    def __init__(self, module: Module) -> None:
        self.module = module
        self.classes: dict[str, Class] = {}
        self.declarations = {
            _names(n)[-1]: n for n in module.root.named_children if n.type in _TYPE_ITEMS
        }

    def owner_of(self, fn: Node) -> Class | None:
        name = _owner_type(fn)
        if name is None or not _has_code(fn):
            return None
        cls = self.classes.get(name)
        if cls is None:
            node = self.declarations.get(name, fn)
            cls = ExtractionScope(self.module).add_class(name, "type", node)
            self.classes[name] = cls
        cls.start_line = min(cls.start_line, start_line(fn))
        cls.end_line = max(cls.end_line, end_line(fn))
        return cls


def _container_name(node: Node) -> str:
    if node.type == "impl_item":
        return _type_name(node.child_by_field_name("type")) or "<impl>"
    return ".".join(_names(node))


def _add_container(scope: ExtractionScope, node: Node) -> None:
    cls = scope.add_class(_container_name(node), _CONTAINERS[node.type], node)
    for fn in node.named_children:
        if fn.type == "fn_item":
            _add_function(scope.in_class(cls), fn)


def _has_code(fn: Node) -> bool:
    """False for a signature (trait, service) and for `fn f() = @extern(..)`."""
    return type_of(fn.child_by_field_name("body")) not in ("", "attribute")


def _add_function(scope: ExtractionScope, node: Node) -> None:
    if not _has_code(node):
        return
    names = _names(node)
    if scope.cls is not None:
        _add_unit(scope, node, names[-1], "method")
    else:
        _add_unit(scope, node, ".".join(names), "function")


def _add_unit(scope: ExtractionScope, node: Node, name: str, kind: str) -> None:
    scope.add(
        Function(
            name=name,
            qualname=f"{scope.prefix}{name}",
            kind=kind,
            start_line=start_line(node),
            end_line=end_line(node),
            params=_params(node) if kind != "test" else [],
            body=node.child_by_field_name("body"),
            class_name=scope.cls.name if scope.cls else None,
        )
    )
