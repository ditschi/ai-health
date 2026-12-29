"""Blood adapter: extraction, golden metrics, Blood-specific constructs.

The grammar isn't in the language pack yet, so most of these run only where
it is installed (`scripts/build_blood_grammar.py`)."""

from pathlib import Path

import pytest
from helpers import check_base_types, findings_of, git, metric_table

from aihealth import lang, mcp_server
from aihealth.cli import main
from aihealth.config import Config
from aihealth.delta import run_delta
from aihealth.engine import scan
from aihealth.lang import adapter_for, grammars, is_supported, parse_file, parse_source
from aihealth.lang.base import iter_nodes
from aihealth.metrics import function_metrics
from aihealth.smells import lcom4

FIXTURE = Path(__file__).parent / "fixtures" / "sample.blood"
HAS_GRAMMAR = grammars.is_available("blood")
needs_grammar = pytest.mark.skipif(not HAS_GRAMMAR, reason="the Blood grammar isn't installed")


def metrics(src: str) -> dict[str, tuple[int, int, int]]:
    """qualname -> (cyclomatic, cognitive, max nesting)"""
    module = parse_source(src.encode(), "x.blood")
    assert module.error_count == 0
    ms = [function_metrics(f, adapter_for("x.blood")) for f in module.all_functions()]
    return {m.qualname: (m.cyclomatic, m.cognitive, m.max_nesting) for m in ms}


def body_metrics(body: str) -> tuple[int, int, int]:
    return metrics(f"fn f(x: u64) {{\n{body}\n}}\n")["f"]


# --- availability ---------------------------------------------------------------------


def test_supported_only_with_the_grammar():
    assert is_supported("src/main.blood") is HAS_GRAMMAR


def test_grammar_comes_from_the_pack_or_a_module(monkeypatch):
    monkeypatch.setattr(grammars, "available_languages", lambda: ["blood"])
    assert grammars.is_available("blood")
    monkeypatch.setattr(grammars, "available_languages", list)
    monkeypatch.setitem(grammars._MODULES, "blood", "no_such_module")
    assert not grammars.is_available("blood")
    assert not grammars.is_available("klingon")


NOT_SCORED = "Blood: grammar not installed"


@pytest.fixture
def no_grammar(monkeypatch):
    """As in an installation without the grammar, also where there is one."""
    monkeypatch.delitem(lang._BY_EXT, ".blood", raising=False)
    monkeypatch.setitem(lang._NO_GRAMMAR, ".blood", NOT_SCORED)


@pytest.fixture
def project(tmp_path):
    """One committed Python file and two Blood files, one of them excluded."""
    (tmp_path / "vendored").mkdir()
    (tmp_path / "app.py").write_text("def f():\n    return 1\n")
    (tmp_path / "main.blood").write_text("fn main() { g() }\n")
    (tmp_path / "vendored/lib.blood").write_text("fn lib() { g() }\n")
    (tmp_path / ".aihealth.toml").write_text('[scan]\nexclude = ["vendored/*"]\n')
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "x")
    return tmp_path


def excluding_config() -> Config:
    config = Config()
    config.data["scan"]["exclude"] = ["vendored/*"]
    return config


def test_scan_reports_files_without_a_grammar(project, no_grammar, capsys):
    assert main(["scan", str(project)]) == 0
    out = capsys.readouterr().out
    assert f"not scored: 1 file(s) (1 {NOT_SCORED}; --format json lists them)" in out


def test_scan_at_a_revision_reports_them_too(project, no_grammar):
    result = scan(project, excluding_config(), "HEAD")
    assert result.skipped == [("main.blood", NOT_SCORED)]


def test_delta_reports_changed_files_without_a_grammar(project, no_grammar):
    for name in ("main.blood", "vendored/lib.blood"):
        (project / name).write_text("fn changed() { g() }\n")
    result = run_delta(project, excluding_config())
    assert result.skipped == [("main.blood", NOT_SCORED)]


def test_scanning_one_file_names_the_missing_grammar(project, no_grammar, capsys):
    assert main(["scan", str(project / "main.blood")]) == 2
    assert NOT_SCORED in capsys.readouterr().err


def test_mcp_tools_name_the_missing_grammar(project, no_grammar):
    path = str(project / "main.blood")
    with pytest.raises(mcp_server.ToolInputError, match=NOT_SCORED):
        mcp_server.score_file(path)
    with pytest.raises(mcp_server.ToolInputError, match=NOT_SCORED):
        mcp_server.preview_change(path, "fn main() { h() }\n")


@needs_grammar
def test_nothing_is_reported_with_the_grammar(project):
    result = scan(project, excluding_config())
    assert [f.path for f in result.files] == ["app.py", "main.blood"]
    assert result.skipped == []


# --- the grammar ----------------------------------------------------------------------

NODE_TYPES = """
fn_item struct_item enum_item trait_item impl_item service_item layer_item test_item
parameters parameter if_expr match_expr match_arm for_expr catch_expr catch_arm closure
comprehension let_statement statement block block_params call_expr member_expr path
path_segment primary binary_expr line_comment doc_comment string number attribute
"""


@needs_grammar
def test_node_types():
    module = parse_file(FIXTURE)
    assert module.error_count == 0
    assert set(NODE_TYPES.split()) <= {n.type for n in iter_nodes(module.root)}


@needs_grammar
def test_syntax_that_older_grammars_reject():
    """Grammars before Blood 0.0.26 fail on `let assert` and split a call
    with a bare trailing closure into two statements."""
    src = b"fn f() {\n let assert .Ok(v) = try g()\n xs.each { y => h(y) }\n}\n"
    module = parse_source(src, "x.blood")
    assert module.error_count == 0
    assert "call_block_expr" in {n.type for n in iter_nodes(module.root)}


# --- extraction -----------------------------------------------------------------------

FIXTURE_UNITS = """
Priced.label method
Line.price method
MemStore.load method
Line.new method
Line.total method
text.shorten function
sum_even function
"""


@needs_grammar
def test_fixture_units_and_kinds():
    expected = [tuple(line.split()) for line in FIXTURE_UNITS.strip().splitlines()]
    expected.append(("sums only the even numbers", "test"))
    assert [(f.qualname, f.kind) for f in parse_file(FIXTURE).all_functions()] == expected


@needs_grammar
def test_methods_are_grouped_by_type():
    classes = {(c.kind, c.name): c for c in parse_file(FIXTURE).classes}
    assert list(classes) == [
        ("trait", "Priced"),
        ("impl", "Line"),
        ("service", "Store"),
        ("layer", "MemStore"),
        ("type", "Line"),
    ]
    line = classes["type", "Line"]  # from the struct to its last method
    assert (line.start_line, line.end_line) == (4, 40)


@needs_grammar
def test_parameters_skip_the_receiver():
    fns = {f.qualname: f for f in parse_file(FIXTURE).all_functions()}
    params = {
        name: [(p.name, p.type_text, p.named) for p in fns[name].params]
        for name in ("Line.new", "Line.total", "Line.price", "sum_even")
    }
    assert params == {
        "Line.new": [("sku", "str", False), ("qty", "u64", True)],
        "Line.total": [("rate", "u64", False)],
        "Line.price": [],
        "sum_even": [("xs", "Vec<u64>", False), ("log", "Vec<str>", False)],
    }


# --- golden metrics ---------------------------------------------------------------------

SONAR = """
fn sum_of_primes(max: u64) -> u64 {
    let total: u64 = 0
    for i in 1..=max {
        let prime = true
        for j in 2..i {
            if i % j == 0 {
                prime = false
                break
            }
        }
        if prime { total += i }
    }
    total
}
fn get_words(n: u64) -> str {
    match n { 1 => "one", 2 => "a couple", 3 => "a few", _ => "lots" }
}
fn seq(a: bool, b: bool, c: bool, d: bool, e: bool, f: bool) -> bool {
    a && b && c || d || e && f
}
fn fact(n: u64) -> u64 { if n <= 1 { 1 } else { n * fact(n - 1) } }
"""

SONAR_EXPECTED = """
sum_of_primes 5 8 3   # no labelled jump in Blood: a flag and a second if instead
get_words 4 1 1       # `_` is not a path of its own
seq 6 3 0
fact 2 3 1            # if, else, recursion
"""


@needs_grammar
def test_sonar_examples():
    assert metrics(SONAR) == metric_table(SONAR_EXPECTED)


BODIES = {
    "else-if": ("if x > 1 { 1 } else if x > 0 { 2 } else { 3 }", (3, 3, 1)),
    "let-else": ("let .Some(v) = g(x) else { return }", (2, 1, 1)),
    "let": ("let v = g(x)", (1, 0, 0)),
    "guarded default": ("match x { 1 => 1, _ if x > 9 => 2, _ => 3 }", (3, 1, 1)),
    "loop with state": ("loop (i: u64 = 0) { if i > 3 { break }\n continue(i + 1) }", (3, 3, 2)),
    "while": ("while x is .Some(v) && v > 0 { h(v) }", (3, 2, 1)),
    "catch": ("g(x) catch { .A => 0, .B => 1 }", (3, 2, 1)),
    "try": ("try { g(x)? } catch { E => 1 }", (2, 1, 1)),
    "propagation and default": ("let a = g(x)?\n let b = h(a) ?? 0", (1, 0, 0)),
    "comprehension": ("[e * 2 for e in xs if e.ok]", (2, 0, 0)),
    "provide": ("provide { std.mem.Arena } { g(x) }", (1, 0, 0)),
    # an if inside a closure sits one level deeper
    "brace closure": ("xs.map({ y => if y > 0 { 1 } else { 0 } })", (2, 3, 1)),
    "brace closure with types": ("xs.map({ (y: u64) -> u64 => if y > 0 { 1 } })", (2, 2, 1)),
    "pipe closure": ("xs.map(|y| if y > 0 { 1 } else { 0 })", (2, 3, 1)),
    "trailing closure": ("retry() { if x > 0 { g(x) } }", (2, 2, 1)),
    "bare trailing closure": ("xs.each { y => if y > 0 { g(y) } }", (2, 2, 1)),
    "plain block": ("{ if x > 0 { g(x) } }", (2, 1, 1)),
}


@needs_grammar
@pytest.mark.parametrize("name", BODIES)
def test_constructs(name):
    body, expected = BODIES[name]
    assert body_metrics(body) == expected


RECURSION = """
fn Tree.size(t: Tree) -> u64 { Tree.size(t.left) + t.size() }
fn Tree.new() -> Tree { Vec.new() }
fn Tree.walk(t: Tree) { walk(t) }
impl Show for Tree { fn show(self: Self) -> str { self.show() } }
fn go<T>(n: T) { go<T>(n) }
"""


@needs_grammar
def test_recursion_needs_the_right_owner():
    cognitive = {name: m[1] for name, m in metrics(RECURSION).items()}
    assert cognitive == {
        "Tree.size": 2,
        "Tree.new": 0,  # another type's `new`
        "Tree.walk": 0,  # a free function of the same name
        "Tree.show": 1,
        "go": 1,
    }


@needs_grammar
def test_conditions():
    src = "fn f(a: bool, b: bool) -> bool {\n if !(a && b) || a { g() }\n a || b\n}"
    module = parse_source(src.encode(), "x.blood")
    found = function_metrics(module.functions[0], adapter_for("x.blood")).bool_exprs
    assert [(b.operators, b.is_condition) for b in found] == [(2, True), (1, False)]


# --- smells ------------------------------------------------------------------------------

BASE_TYPES = """
u64 => u64
view [Order] => Order
[u8; 32] => u8
Vec<shop.Line> => Line
std.Map<str, Vec<u64>> => str u64
Option<view Line> => Line
dyn std.Show => Show
(u64) -> str => -
|u64| -> str => -
fn(u64) => -
(u64, str) => -
"""


@needs_grammar
def test_base_types():
    check_base_types("x.blood", BASE_TYPES)


COHESION = """
struct Two { a: u64, b: u64 }
fn Two.read_a(t: Two) -> u64 { t.a }
fn Two.set_a(mut t: Two, v: u64) { t.a = v }
fn Two.read_b(t: Two) -> u64 { t.b.to_u64() }
fn Two.both(t: Two) -> u64 { t.read_b() }
fn Two.new() -> Two { Two { a: 1, b: 2 } }
"""


@needs_grammar
def test_member_refs_follow_the_receiver():
    module = parse_source(COHESION.encode(), "x.blood")
    refs = adapter_for("x.blood").member_refs(module.classes[0])
    assert {k: v & {"a", "b", "read_b"} for k, v in refs.items()} == {
        "Two.read_a": {"a"},
        "Two.set_a": {"a"},
        "Two.read_b": {"b"},
        "Two.both": {"read_b"},
        "Two.new": set(),
    }
    assert lcom4(module.classes[0], adapter_for("x.blood")) == 2


@needs_grammar
def test_copied_functions_are_duplication():
    body = "\n".join(f'    if x > {i} {{ out.push("step{i}", x + {i}) }}' for i in range(9))
    src = f"fn a(x: u64) {{\n{body}\n}}\nfn b(x: u64) {{\n{body}\n}}\n"
    assert len(findings_of(src, "x.blood", "code_duplication")) == 2


@needs_grammar
@pytest.mark.parametrize("src", ["fn", "fn Line.", "impl for", "let .Some(", 'test "', "{ =>", "@"])
def test_half_typed_code_does_not_crash(src):
    broken = f"fn ok() {{ g() }}\n{src}\n"
    assert findings_of(broken, "x.blood", "complex_method") == []
