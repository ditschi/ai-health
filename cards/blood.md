# blood

How Blood (`.blood`) support was added, how to switch it on, and how to update
it. Blood is a weeks-old, pre-alpha language (github.com/anomalyco/blood) with
a release almost every day, so expect the grammar to need updates.

## State (2026-12-29)

The adapter is on `main` and in 0.9.0, but **off unless its grammar is
installed**: no release of `tree-sitter-language-pack` has it (checked up to
2.3.0; the pack's main branch lists it, and aihealth pins 1.25).

| Part | Where |
|---|---|
| Adapter | `src/aihealth/lang/blood.py` |
| Finds the grammar: the pack first, else a `tree_sitter_blood` module | `src/aihealth/lang/grammars.py` |
| Registers the adapter only if a grammar was found | `ADAPTERS` in `src/aihealth/lang/__init__.py` |
| Builds the module from the pinned grammar | `scripts/build_blood_grammar.py` |
| Tests (skipped without the grammar, so also in CI) | `tests/test_blood.py`, `tests/fixtures/sample.blood` |
| Calibration corpora | `blood:` in `scripts/calibrate.py` |

## Switch it on

```bash
.venv/bin/python scripts/build_blood_grammar.py ~/blood-grammar   # git, curl, Node, C compiler
export PYTHONPATH=~/blood-grammar
aihealth --help | grep -c Blood    # 0 = still off
```

- When off, `scan` and `delta` list `.blood` files as "not scored: Blood:
  grammar not installed" (`missing_grammar` in `lang/__init__.py`), but the
  score covers only the other files. **aihealth 0.9.0 leaves them out without a
  word**, so a Blood project can score a misleading 10.00 there. The hooks stay
  silent about Blood files either way.
- Hooks and the MCP server get `PYTHONPATH` from the process that started
  Claude Code. `/restart` keeps the old environment: quit, and start it from a
  shell that has the variable.

## Why it works this way

- Bundling the parser was rejected: about 20 MB of generated C, and installing
  from source would need a compiler.
- The PyPI package `tree-sitter-blood` was rejected: a third-party fork, first
  published 2026-12-28, without macOS wheels. Installing it does switch Blood
  on, with a grammar nobody calibrated.
- The grammar comes from `editors/tree-sitter` in the Blood repo, at a
  release. That directory has no generated `parser.c`, so the script runs the
  tree-sitter CLI, at the version in Blood's own
  `.github/workflows/sync-tree-sitter.yml`.
- `anomalyco/tree-sitter-blood` has the generated parser but lags behind. Its
  2026-12-22 version, which the pack's main branch pins, left syntax errors in
  124 of 6,832 files; release v0.0.26 leaves 3. Scores differ by 0.001 at most.

## Grammar notes

- A function's dotted name is several `name` children (dots included as
  anonymous nodes). A capitalised second-to-last part is a type (`Line.total`,
  a method), otherwise it's a namespace.
- An else-if is an `if_expr` child without a field; the final else has field
  `else`; `let ... else` has field `otherwise`.
- Closures: `{ x => .. }` is a `block` whose second child is `block_params`,
  `=>` or `(`; `|x| ..` a `closure`; `f() { .. }` and `xs.map { x => .. }`
  a `call_block_expr`.
- `@extern(..)` as a body is an `attribute`: no code, not a unit.

## Check whether an update is needed

From the repo root, needs `gh` and `jq`. Three questions, cheapest first:

1. **Is there a newer grammar?** Same hashes twice: nothing to update,
   however many Blood releases there have been since.

   ```bash
   pinned=$(sed -n 's/^COMMIT = "\(.*\)"/\1/p' scripts/build_blood_grammar.py)
   latest=$(gh api repos/anomalyco/blood/releases/latest --jq .tag_name)
   for ref in "$pinned" "$latest"; do
     echo "$ref"
     for f in grammar.js src/scanner.c; do
       gh api "repos/anomalyco/blood/contents/editors/tree-sitter/$f?ref=$ref" --jq '"  \(.sha) \(.path)"'
     done
   done
   ```

2. **Does the language pack ship Blood yet?** `null` means no. Otherwise
   follow "When the language pack ships Blood".

   ```bash
   tag=$(gh api repos/xberg-io/tree-sitter-language-pack/releases/latest --jq .tag_name)
   echo "$tag: $(gh api "repos/xberg-io/tree-sitter-language-pack/contents/sources/language_definitions.json?ref=$tag" \
     -H 'Accept: application/vnd.github.raw' | jq -c .blood)"
   ```

3. **Does the newer grammar matter?** Hashes differ, so look for either:
   - valid code (it passes `blood check`) that `aihealth scan FILE` reports
     with "syntax error(s): score may be partial";
   - new syntax or renamed nodes in the `grammar.js` diff.

   With neither, waiting is fine: scores barely moved between the 2026-12-22
   grammar and v0.0.26. Otherwise update.

Check when a scan reports syntax errors in Blood code that compiles, and
before each aihealth release. Last checked 2026-12-29: v0.0.26 was the newest
release and is the pinned one; pack 2.3.0 had no Blood.

## Update to a newer Blood release

1. Look at what changed in `editors/tree-sitter/grammar.js` between the pinned
   `COMMIT` and the new tag: renamed node types or fields break the adapter
   silently, because an unknown node just gets no role.
2. In `scripts/build_blood_grammar.py` set `COMMIT` to the tag's commit
   (`gh api repos/anomalyco/blood/commits/vX.Y.Z --jq .sha`) and the version
   in its comment. If Blood's workflow uses another CLI version, change `CLI`
   and all four checksums. Blood pins only linux-x64; compute the others.
3. Build into a **new** directory, so the old grammar stays for comparison:
   `.venv/bin/python scripts/build_blood_grammar.py NEW`
4. `PYTHONPATH=NEW .venv/bin/pytest tests/test_blood.py`. For new syntax, add
   it to the fixture or `BODIES`, then change the adapter.
5. Compare old and new on real code (a clone of the Blood repo, which holds
   its self-hosted compiler, plus some independent projects):

   ```bash
   PYTHONPATH=OLD .venv/bin/python scripts/snapshot.py --lang blood --out before.json ROOT...
   PYTHONPATH=NEW .venv/bin/python scripts/snapshot.py --lang blood --out after.json ROOT...
   .venv/bin/python scripts/snapshot.py --compare before.json after.json
   ```

   Differences are expected; each should come from code that now parses
   better. Count the files with syntax errors under both grammars:

   ```python
   import sys
   from pathlib import Path
   from aihealth.lang import parse_file

   files = [p for p in Path(sys.argv[1]).rglob("*.blood") if p.is_file()]
   print(len(files), "files, with syntax errors:", sum(parse_file(p).error_count > 0 for p in files))
   ```

6. If scores moved noticeably, run `scripts/calibrate.py --only blood:`
   (`AIHEALTH_BLOOD_CORPORA` names the clones' directory; use a fresh `--cache`)
   and update the Blood table in the scoring card.
7. Update this card (the "last checked" line too) and `CHANGELOG.md`. A new `COMMIT` alone needs no release:
   the script isn't in the installed package. An adapter change that alters
   scores is a minor version.
8. Rebuild `~/blood-grammar`, or the installed aihealth keeps the old grammar.

## When the language pack ships Blood

`grammars.py` prefers the pack, so Blood turns on for everyone with the
dependency bump, and a `tree_sitter_blood` module is then ignored.

1. Moving from 1.25 to 2.x is a task of its own: its API changed, Intel Macs
   are dropped and the Swift grammar is updated. Snapshot every language
   before and after.
2. Check which grammar commit the pack pins. If it's the old mirror,
   `test_syntax_that_older_grammars_reject` fails on purpose: decide whether
   to accept that or wait.
3. Run steps 4-6 above with the pack's grammar and no `PYTHONPATH`.
4. Remove what was temporary: `_MODULES` and its use in `grammars.py`, the
   condition in `ADAPTERS`, `_NO_GRAMMAR` and `missing_grammar`, the "(and Blood)" suffix, the `needs_grammar`
   skips, the build script, and the "switched off" text in README.
5. Add Blood to the language lists (README, AGENT-INSTALL, CLAUDE.md, project
   plan, MCP instructions), write the CHANGELOG line, bump the minor version.
6. Tell the user to drop the `PYTHONPATH` line from `~/.zshrc` and delete
   `~/blood-grammar`.
