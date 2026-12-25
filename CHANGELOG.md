# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses semantic versioning.

## [0.1.0] - Unreleased

The skill, its folder, its command and the repository are now called shockwave. Report schema names changed with it.

Released under the MIT license.

### Security

- `--worktree` and `--unstaged` no longer run any git command that reads working-tree content;
  changes are computed in Python from raw blobs, so repository filter drivers cannot execute
  (independent review C1). Filter keys are reported as `flagged`, not `neutralized`.
- Redaction covers assignment-style secrets in code, JSON, `.env`, YAML and Dockerfile forms,
  tokens glued to other text and AWS secret keys; sensitive config values are never hashed (H1).
- `--files` targets that escape through a link are blocked (L4).
- Lines that name a secret anywhere (env var defaults, headers, call arguments) have their other
  string literals masked; Basic auth, `curl -u`, webhook URLs, secret query parameters and the
  Dockerfile `ENV KEY value` form are redacted (re-verification N2).

### Fixed

- `--worktree` and `--unstaged` no longer hang on large files in which many lines look the same,
  such as a changed lock file or generated data. Comparing 20,000 such lines took from many seconds
  to hours; now a file takes a few seconds at most. Moved files are found among up to 2,500 pairs
  without comparing every pair in full. Ordinary files get exactly the same result as before.
- Python imports of packages and modules outside the known import roots are no longer mistaken for
  third-party packages. A script or test now links to modules in its own folder (observed), and a
  package anywhere else in the repository is matched by name (inferred). A name that fits several
  packages is reported as an uncertainty instead of being guessed. Before this fix such dependents
  were missing from a report marked complete.
- `--diff-file` status is verified per file with exact, anchored matching; end-of-file and
  `-U0` deletions are no longer turned into modifications; contradictions with
  `--change-status` are warnings; `compare-options` treats alternatives as proposed (C2).
- Ancestor package `__init__.py` files are dependencies of every submodule importer (H2).
- Files over `--max-file-bytes` or with parse errors make the run partial and are listed as
  uncertainty; budgets below 1 are usage errors (M1).
- Every non-literal dynamic import is reported, with repository-wide counts (M2).
- Input that is not a unified diff fails (exit 4); malformed hunks make the run partial (M3).
- `impact.nodes` is complete (`nodes_total` added) (M4).
- Sparse checkouts and assume-unchanged files are no longer reported as deleted or modified in
  `--worktree` and `--unstaged`; git's own index flags are honoured (re-verification N1).
- Sequencing reports only real cycles (SCCs); clearer "may need updating" wording; no temporary
  directory left after blocked runs; output paths checked before any write; proposals scanned
  for instruction-like text; URLs no longer trigger instruction detection; higher required
  arity is breaking for TypeScript too (L1 to L8).

### Added

- README rewritten so that newcomers and technical readers both find their way. A test keeps its example equal to what the tool prints.
- Commands: `capabilities`, `analyze`, `dependents`, `symbols`, `graph`, `compare-options`.
- Change selectors: `--staged`, `--unstaged`, `--worktree` (with untracked files),
  `--base/--head` with `--merge-base`, `--diff-file` (applied or not detected, in-memory
  reconstruction of the other state), `--files`, `--symbol` (`--symbol-change`),
  `--proposal-file` (lexical target matching).
- Typed dependency graph: files, modules, symbols, routes, tests, config keys, env vars,
  database entities, artifacts, external packages; edges with provenance and certainty.
- Python adapter (ast) and JavaScript/TypeScript adapter (tokenizer) with module resolution for
  `src/` layouts, namespace packages, tsconfig paths with `extends`, npm/yarn/pnpm workspaces,
  TS ESM `.js` mapping, re-export barrels and CommonJS.
- Generic adapters: JSON/TOML/INI keys, `.env` templates, SQL DDL, Prisma, Dockerfile,
  GitHub workflows, `package.json`, `requirements*.txt`, `pyproject.toml`.
- Two-phase reverse traversal (observed static edges, then runtime/inferred), impact modes,
  ghost nodes for removed entities, before/after graph delta, external consumer surfaces.
- Test intelligence, explainable risk rubric (`assets/risk-rubric.json`), versioned report
  schema with a stdlib validator, Markdown and JSON output, opt-in content-addressed cache.
- Hardened git wrapper with configuration preflight; filesystem boundary enforcement;
  excerpt sanitization, secret redaction and instruction-like text flagging.
- Contract drift (`contracts`): Python signatures, fields and auth decorators (supported); JS/TS
  parameters, exports and interface fields, SQL and Prisma schema, event payloads (heuristic);
  routes, configuration keys, environment variables, dependencies and package manifests.
- Advisory sequencing (`sequencing`): compatibility-first with provider-before-consumer caller
  order, expand/contract, dual-read, feature flag, provider-first ordering, rollback notes.
- `compare-options`: alternative implementations compared by observed dependents, impact,
  contract changes, uncertainty and risk, with an explicit "smaller diff is not lower risk" check.
- Tests (unit, resolution, impact semantics, integration, failure scenarios, security,
  standalone install, cache, mutation evaluation), repository tooling and CI definition.
