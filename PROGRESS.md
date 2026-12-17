# PROGRESS

Last updated: 2026-12-16. Version 0.1.0 (unreleased). Local repository only: no remote, nothing pushed.

## Current state

- P0 and P1 complete (see CHANGELOG for the feature list).
- Independent review (`docs/review/independent-review-2026-12-16.md`): 2 critical, 2 high,
  4 medium and 8 low findings. All 16 are fixed, each with a regression test built from the
  reviewer's reproduction (`tests/test_review_regressions.py`); every new reproduction test was
  run against the pre-fix code and failed there, except the guards noted below.
- Release readiness: **experimental until the maintainer re-reviews the fixes and runs live
  agent tests**. No known open critical or high defect.
- Pending maintainer decisions: the project will be published under the MIT license (the
  license files are still Apache-2.0 and must be switched by whoever prepares the release) and
  the maintainer prepares the README separately.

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
| 2026-12-16 | Python 3.14.4 | 103 tests, 0 failures, 0 errors (160 s) |
| 2026-12-16 | Python 3.13.14 | 103 tests, 0 failures, 0 errors (150 s) |

Tools on the same tree: `validate_skill` valid; `security_lint` 0 problems; `check_stdlib_only`
0 problems (Python 3.10 grammar); `scan_secrets` 0 findings; `package_skill` two builds with
identical sha256.

Scenario coverage from earlier milestones (still executed): circular imports, dynamic imports,
reflection and DI, aliases, renames/deletions/untracked files, shallow clone, npm and pnpm
workspaces, generated and vendored code, Flask/FastAPI/Django/Express/Next.js routes, multiple
package managers, shared DB table, cross-service HTTP, external consumers, 3,000-file
repository, malicious comments, stale and corrupt cache, no `.git`, dangerous `.git/config`;
mutation evaluation 4 of 4 detected.

## Not executed

- CI (no remote): Linux, macOS and Python 3.10 to 3.12 untested.
- Live agent runs and the activation, workflow, baseline and cross-model evaluations.
- `skills-ref validate` (the bundled validator mirrors its checks).

## Architectural decisions

`docs/architecture/decisions/`: 0001 readable node ids; 0002 two-phase traversal; 0003 git
hardening (filter part superseded); 0004 stdin for `cat-file --batch`; 0005 diff-file
verification (revised after the review); 0006 working-tree diffs computed in Python.

## Known limitations

- `--worktree`/`--unstaged` do not detect file mode (permission) changes; files with filter
  attributes (for example LFS) are compared as stored bytes. Both are noted in reports.
- Values of sensitive configuration keys are not hashed, so a value-only change to such a key
  is not detected (additions and removals are).
- JS/TS: no method-level symbols; Express/NestJS/FastAPI `include_router` prefixes not composed
  across files; HTTP path matching can over-match.
- Redaction and instruction detection are pattern-based and can miss formats.

## File locations

Skill `skills/blast-radius/`; tests `tests/` (review regressions in
`tests/test_review_regressions.py`); fixtures `fixtures/polyglot/`; evals `evals/`; tools
`tools/`; docs `docs/` (review in `docs/review/`, threat model in `docs/security/`).

## Resume instructions

1. Run the suite (expect the counts above) and the four tools in `tools/`.
2. maintainer: re-review the fixes, switch the license files to MIT if confirmed, run live
   agent tests, then push and run CI when authorized.
