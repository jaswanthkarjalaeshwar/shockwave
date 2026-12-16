# PROGRESS

Last updated: 2026-12-16. Version 0.1.0 (unreleased). Repository is local only (no remote, nothing pushed).

## Current state

P0 complete: deterministic core, SKILL.md and references, security boundaries, JSON and Markdown
output with a versioned schema, tests, standalone install check, tooling, CI definition, docs.
P1 partially complete: before/after graph delta, route/env/config/DB/deploy edges, opt-in cache
and graph export are implemented and tested; contract drift, sequencing and `compare-options`
are not yet implemented (see Pending).

Status: experimental. Not release-ready until the independent review and live agent tests
listed below have been done.

## Completed milestones (commits)

- `f99527c` core: adapters, graph, traversal, CLI (first vertical slice)
- `e691354` report schema, validator, unit/resolution/impact/integration tests
- `2c16c53` failure-scenario, security, standalone, cache, mutation tests
- `43ba823` SKILL.md, references, repository tooling
- `32230c1` license, CI workflow, plugin marketplace entry, README
- `2307035` project and architecture docs, research, threat model, evaluation assets
- (this commit) PROGRESS.md with executed test results: P0 complete

## Executed tests

Command (repository root): `python -m unittest discover -s tests -t .`

| Date | Interpreter | Result |
|---|---|---|
| 2026-12-16 | Python 3.14.4 (Windows 11) | 69 tests, 0 failures, 0 errors, 0 skipped (112 s) |
| 2026-12-16 | Python 3.13.14 (Windows 11) | 69 tests, 0 failures, 0 errors, 0 skipped (93 s) |

Tools, same date: `tools/validate_skill.py` valid; `tools/security_lint.py` 0 problems (28
files); `tools/check_stdlib_only.py` 0 problems; `tools/scan_secrets.py` 0 findings;
`tools/package_skill.py` built twice with identical sha256.

Coverage of the brief's failure scenarios (all executed): circular imports, dynamic imports,
reflection and dependency injection (uncertainty), aliases (Python import-as, tsconfig paths
with extends), renamed/deleted/untracked files, shallow clone (blocked with explanation),
monorepo workspaces (npm and pnpm), generated and vendored code, framework routes (Flask,
FastAPI, Django, Express, Next.js), multiple package managers, shared DB table, cross-service
HTTP, external consumers (npm and Python), 3,000-file generated repository (time bound and
partial status under budget), malicious comments (flagged, results unchanged), stale and
corrupt cache, no `.git` (standard mode), dangerous `.git/config` (fsmonitor neutralized,
filter driver blocks worktree diffs, `core.worktree` blocked). Mutation eval: 4 of 4 detected.

## Not executed

- CI workflow (no remote). Linux/macOS and Python 3.10 to 3.12 runs are therefore untested.
- Live agent runs (Claude Code, Codex, OpenCode), activation, workflow, baseline and
  cross-model evaluations (assets exist under `evals/`, marked NOT EXECUTED).
- `skills-ref validate` (the bundled validator mirrors its documented checks).
- POSIX symlink test (Windows run used a junction instead; the symlink path runs on Linux CI).

## Architectural decisions

`docs/architecture/decisions/`: 0001 readable node ids; 0002 two-phase traversal and impact
modes; 0003 hardened git and worktree refusal under repository filters (and
`--ignore-cr-at-eol` because system git config is ignored); 0004 stdin for `cat-file --batch`;
0005 in-memory reconstruction for `--diff-file`.

## Known bugs and limitations

- `compare-options` is wired in the CLI but its module is not written yet: it currently exits 4.
- Contract drift and sequencing sections are not produced yet (signature changes are still
  reported through `changes.symbols` and `contract_change` findings).
- JS/TS: class methods are not separate symbols; Express `app.use(prefix, router)` prefixes are
  recorded but not composed across files; NestJS module prefixes are not applied.
- FastAPI `include_router(prefix=...)` prefixes are not applied (router constructor prefixes are).
- HTTP consumer matching uses path normalization and suffix matching; it can over-match.
- Python files that fail to parse get approximate symbol ranges (fallback scanner).
- Non-pyproject TOML files are skipped on Python 3.10 (no `tomllib`).

## Security findings

No open findings from self-testing. Self-review fixed during development: Python config-key
extraction double counting; route decorators misread as HTTP client calls; CR-only diff noise
on Windows (system `core.autocrlf` ignored by design); a misplaced build output directory
outside the repository was removed (tooling now defaults to `dist/` inside the repository).
An independent security review has not been done.

## Blockers

None. Independent review and live agent tests need the maintainer.

## File locations

- Skill: `skills/blast-radius/` (SKILL.md, scripts/blast_radius.py, scripts/blast_radius_lib/,
  references/, assets/risk-rubric.json, assets/schemas/report.schema.json, LICENSE.txt)
- Tests: `tests/`; fixtures: `fixtures/polyglot/`; evals: `evals/`; tools: `tools/`
- Docs: `docs/architecture/`, `docs/research/blast-radius.md`, `docs/security/threat-model.md`,
  `docs/evaluation/README.md`, `docs/interop.md`

## Next recommended action

Implement P1 in order: contract drift section (`contracts`), advisory sequencing
(`sequencing`), then `compare-options` (`blast_radius_lib/compare.py`), each with tests; then
request an independent review and live agent runs.
