# PROGRESS

Last updated: 2026-12-16. Version 0.1.0 (unreleased). Local repository only: no remote, nothing pushed.

## Current state

- P0 complete: deterministic core, SKILL.md and references, security boundaries, JSON and
  Markdown output with a versioned schema and validator, tests, standalone install check,
  repository tooling, CI definition, documentation.
- P1 complete: before/after graph delta, contract drift, route/env/config/DB/deploy edges,
  advisory sequencing, `compare-options`, opt-in cache, graph export.
- Release readiness: **experimental**. Remaining release gates: an independent review (mission
  section 20) and live agent tests on Claude Code, Codex and OpenCode. Both need the maintainer.

## Completed milestones (commits)

| Commit | Milestone |
|---|---|
| `f99527c` | First vertical slice: adapters, graph, traversal, CLI |
| `e691354` | Report schema and validator; unit, resolution, impact, integration tests |
| `2c16c53` | Failure-scenario, security, standalone, cache and mutation tests |
| `43ba823` | SKILL.md, references, repository tooling |
| `32230c1` | License, CI workflow, plugin marketplace entry, README |
| `2307035` | Project, architecture, research, threat model and evaluation docs |
| `2bb4f7c` | P0 complete with recorded test results |
| `10e558c` | Contract drift, advisory sequencing, compare-options (P1 complete) |

## Executed tests

Command (repository root): `python -m unittest discover -s tests -t .`

| Date | Interpreter (Windows 11, git 2.51) | Result |
|---|---|---|
| 2026-12-16 | Python 3.14.4 (with `-W error::ResourceWarning`) | 75 tests, 0 failures, 0 errors, 0 skipped (92 s) |
| 2026-12-16 | Python 3.13.14 | 75 tests, 0 failures, 0 errors, 0 skipped (82 s) |

Tools on the same tree: `tools/validate_skill.py` valid (SKILL.md body 134 lines);
`tools/security_lint.py` 0 problems in 31 files; `tools/check_stdlib_only.py` 0 problems
(Python 3.10 grammar); `tools/scan_secrets.py` 0 findings; `tools/package_skill.py` two builds
with identical sha256. Markdown rendering smoke-tested for every command.

Scenario coverage (all executed): circular imports; dynamic imports, reflection and dependency
injection reported as uncertainty; aliases (Python import-as, tsconfig paths with `extends`);
renamed, deleted and untracked files; shallow clone (blocked with explanation); npm and pnpm
workspaces; generated and vendored code; Flask, FastAPI, Django, Express and Next.js routes;
multiple package managers; a table shared by two services; cross-service HTTP; external
consumers (npm and Python); a 3,000-file generated repository (time bound, partial under
budget); malicious comments (flagged, results unchanged); stale and corrupt cache; no `.git`
(standard mode); dangerous `.git/config` (fsmonitor neutralized, repository filter driver
blocks working-tree diffs, `core.worktree` redirect blocked); path traversal, junction escape,
credential files, broad roots, git option injection, bidi characters, secret redaction.
Mutation evaluation: 4 of 4 mutations detected. Contract drift, sequencing and compare-options
have their own tests (`tests/test_contracts_sequencing_compare.py`).

## Not executed

- CI (no remote): Linux, macOS and Python 3.10 to 3.12 are untested.
- Live agent runs, activation, workflow, baseline and cross-model evaluations (assets under
  `evals/`, marked NOT EXECUTED). `skills-ref validate` (the bundled validator mirrors it).
- The POSIX symlink branch of the escape test (Windows ran the junction branch).

## Architectural decisions

`docs/architecture/decisions/`: 0001 readable node ids; 0002 two-phase traversal and impact
modes; 0003 hardened git, worktree refusal under repository filters, `--ignore-cr-at-eol`;
0004 stdin for `cat-file --batch`; 0005 in-memory state reconstruction for `--diff-file`.

## Known limitations (documented, not defects)

- JS/TS: class methods are not separate symbols; Express `app.use(prefix, router)` prefixes and
  NestJS module prefixes are not composed across files; auth middleware is not detected.
- FastAPI `include_router(prefix=...)` prefixes are not applied (router constructor prefixes are).
- HTTP consumer matching uses path normalization and suffix matching and can over-match.
- Python files that fail to parse get approximate symbol ranges (fallback scanner).
- Non-pyproject TOML is skipped on Python 3.10 (no `tomllib`); pyproject uses a small fallback.
- Alembic/Django migration operations are not read as schema changes (SQL and Prisma are).
- The risk rubric thresholds are judgement calls, documented as a prioritization aid.

## Security findings

No open findings from self-testing. Fixed during development: route decorators misread as HTTP
client calls; partial config keys from nested subscripts; CR-only diff noise when system git
config is ignored; CommonJS bindings scoped too narrowly; broken-reference findings missing a
second removed file. A stray packaging output directory created outside the repository during
development was deleted. No independent security review yet.

## Blockers

None for the maintainer. Independent review and live agent testing need the maintainer.

## File locations

- Skill (the only installable part): `skills/blast-radius/` with `SKILL.md`,
  `scripts/blast_radius.py`, `scripts/blast_radius_lib/`, `references/`,
  `assets/risk-rubric.json`, `assets/schemas/report.schema.json`, `LICENSE.txt`.
- Tests `tests/`, fixtures `fixtures/polyglot/`, evals `evals/`, tools `tools/`, CI
  `.github/workflows/ci.yml`, plugin entry `.claude-plugin/marketplace.json`.
- Docs: `docs/architecture/`, `docs/research/blast-radius.md`, `docs/security/threat-model.md`,
  `docs/evaluation/README.md`, `docs/interop.md`.

## Resume instructions

1. `python -m unittest discover -s tests -t .` (expect 75 passing) and the four checks in
   `tools/`.
2. Next work, in order: independent review findings; live agent runs (update COMPATIBILITY.md
   with version, model, date); push and run CI when a remote is authorized; then ROADMAP items.
