# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses semantic versioning.

## [0.1.0] - Unreleased

### Added

- Commands: `capabilities`, `analyze`, `dependents`, `symbols`, `graph`.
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
- Tests (unit, resolution, impact semantics, integration, failure scenarios, security,
  standalone install, cache, mutation evaluation), repository tooling and CI definition.
