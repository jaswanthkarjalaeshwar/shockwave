# PROGRESS

Last updated: 2026-12-24. Version 0.1.0 (early release). Published at github.com/jaswanthkarjalaeshwar/shockwave.

## Current state

- All planned 0.1.0 features are implemented (see CHANGELOG for the list). License: MIT.
- Independent review (`docs/review/independent-review-2026-12-16.md`): 2 critical, 2 high,
  4 medium and 8 low findings. All 16 are fixed, each with a regression test built from the
  reviewer's reproduction (`tests/test_review_regressions.py`); every new reproduction test was
  run against the pre-fix code and failed there, except the guards noted below.
- Re-verification (appended to the review file): all 16 original findings confirmed fixed; two new
  high findings (N1 sparse checkout reported as deletions, N2 residual redaction gaps) are fixed
  with regression tests; N3 (slower working-tree path) is recorded as a known limitation.
- Release readiness: **early release**. Live runs in Codex and OpenCode passed on 2026-12-23
  (`docs/evaluation/runtime-tests.md`) and CI passes on every push. In Claude Code the install
  works; a live run is still open. No known open critical or high defect.

## Review findings and status

| ID | Finding | Status | Commit |
|---|---|---|---|
| C1 | Filter drivers ran under `--worktree`/`--unstaged` (untracked or nested attributes, upper-case name, >1 MiB file, info/attributes) | Fixed structurally: no git command reads working-tree content (ADR 0006); preflight reports filters as `flagged` | `a8869f8` |
| C2 | EOF and `-U0` deletions in unapplied diffs reported as applied modifications | Fixed: per-file exact, anchored verification; empty sides are not evidence; contradictions warned; compare-options defaults to proposed | `a8869f8` |
| H1 | Assignment-style and glued secrets leaked into JSON, Markdown, `symbols` | Fixed: new redaction rules plus false-positive guards; JS parameter text redacted; no hashes of sensitive config values | `e9bc25b` |
| H2 | Ancestor package `__init__.py` not a dependency of submodule importers | Fixed: `package_init` edges for every import and `package_init_self` per module; `__init__.py` targets treated as module-level | `e9bc25b` |
| M1 | Too-large or unparsable files left status complete | Fixed: partial plus uncertainty entries; budgets below 1 rejected | `4564ea5` |
| M2 | Non-literal dynamic imports dropped unless on a traversal path | Fixed: all listed, with `in_impact_scope`; repository counts in coverage | `4564ea5` |
| M3 | Garbage or malformed diffs reported complete | Fixed: not-a-diff fails (exit 4); malformed hunks excluded, partial | `a8869f8` |
| M4 | `impact.nodes` capped at 3,000 | Fixed: complete list plus `nodes_total` | `4564ea5` |
| L1 | False cycles in sequencing | Fixed: Tarjan SCCs, only real cycles reported | `6388418` |
| L2 | "May need updating" overstated | Fixed: direct versus transitive wording | `6388418` |
| L3 | Temporary hooks directory leaked on blocked runs | Fixed in `a8869f8` (cleanup in `finally`); test in `6388418` | `a8869f8` |
| L4 | `--files` target behind an escaping link accepted | Fixed: realpath containment for user paths and listed files; blocked | `6388418` |
| L5 | `--json-out` written before `--md-out` refused | Fixed: all output paths validated first; directories rejected | `6388418` |
| L6 | Proposal not scanned for instruction-like text | Fixed | `6388418` |
| L7 | `admin:` inside URLs flagged as instructions | Fixed: URLs removed before matching | `6388418` |
| L8 | TS higher required arity only "potentially breaking" | Fixed: breaking (support stays heuristic) | `6388418` |
| N1 | Clean sparse checkout reported as deletions (regression from C1) | Fixed: skip-worktree and assume-unchanged entries honoured via `git ls-files -v`; staged changes to them still reported | this round |
| N2 | Secrets in env-read defaults, headers, `curl -u`, `ENV KEY value`, webhook URLs | Fixed: line-level name-based masking plus value patterns, with false-positive guards | this round |
| N3 | Working-tree path about 1.7 times slower on 6,001 files | Known limitation (below) | n/a |

Not adopted from the reviewer's suggestions, with reasons: passing `-c filter.<name>.clean=`
overrides (unnecessary once no git command reads working-tree content, and empty-value
semantics were not verified here); listing reflection and DI constructs repository-wide (only
dynamic imports are listed repository-wide, the rest when in changed or impacted files, to keep
reports readable; counts for all kinds are in `coverage.dynamic_constructs`). Tests that also
pass on pre-fix code: the H1 false-positive guard and the L3 test (L3 was fixed together with C1).
The old test asserting that filters "block" worktree mode was replaced by a stronger one
(`test_filter_driver_never_runs_in_any_mode`) because the design changed from refusal to a
structural control.

## Executed tests

Command (repository root): `python -m unittest discover -s tests -t .`

| Date | Interpreter (Windows 11, git 2.51) | Result |
|---|---|---|
| 2026-12-24 | Python 3.14.4 | 120 tests, 0 failures, 0 errors, each test in a process of its own |
| 2026-12-24 | Python 3.13.14 | 120 tests, 0 failures, 0 errors, each test in a process of its own |

Tools on the same tree: `validate_skill` valid; `security_lint` 0 problems; `check_stdlib_only`
0 problems (Python 3.10 grammar); `scan_secrets` 0 findings; `package_skill` two builds with
identical sha256.

Scenario coverage (still executed): circular imports, dynamic imports,
reflection and DI, aliases, renames/deletions/untracked files, shallow clone, npm and pnpm
workspaces, generated and vendored code, Flask/FastAPI/Django/Express/Next.js routes, multiple
package managers, shared DB table, cross-service HTTP, external consumers, 3,000-file
repository, malicious comments, stale and corrupt cache, no `.git`, dangerous `.git/config`;
mutation evaluation 4 of 4 detected.

## Not executed

- None for CI: the first GitHub Actions run (50030435434) passed every job.
- A live run in Claude Code, and the activation, workflow, baseline and cross-model evaluations.
- `skills-ref validate` (the bundled validator mirrors its checks).

## Architectural decisions

`docs/architecture/decisions/`: 0001 readable node ids; 0002 two-phase traversal; 0003 git
hardening (filter part superseded); 0004 stdin for `cat-file --batch`; 0005 diff-file
verification (revised after the review); 0006 working-tree diffs computed in Python.

## Known limitations

- `--worktree`/`--unstaged` do not detect file mode (permission) changes; files with filter
  attributes (for example LFS) are compared as stored bytes. Both are noted in reports.
- `--worktree`/`--unstaged` hash every tracked file instead of trusting cached stat data, so they
  are slower than git on large repositories (about 1.7 times the earlier `git diff` path on a
  6,001-file test repository). A stat-based fast path is a possible future improvement.
- Two versions of a file in which very many lines look the same are compared within a fixed amount
  of work. Beyond that, a few more lines than necessary can count as changed.
- Files outside a sparse-checkout cone are not indexed from disk, so dependents inside them are
  not reported (noted in the report).
- Name-based redaction masks some harmless literals on lines that mention secrets (for example a
  URL assigned to `TOKEN_URL`); this errs on the side of not leaking.
- Values of sensitive configuration keys are not hashed, so a value-only change to such a key
  is not detected (additions and removals are).
- JS/TS: no method-level symbols; Express/NestJS/FastAPI `include_router` prefixes not composed
  across files; HTTP path matching can over-match.
- Redaction and instruction detection are pattern-based and can miss formats.

## File locations

Skill `skills/shockwave/`; tests `tests/` (review regressions in
`tests/test_review_regressions.py`); fixtures `fixtures/polyglot/`; evals `evals/`; tools
`tools/`; docs `docs/` (review in `docs/review/`, threat model in `docs/security/`).

## Resume instructions

1. Run the suite (expect 119 passing) and the four tools in `tools/`.
2. Maintainer: run the live test in Claude Code and update COMPATIBILITY.md.
