# Research: change-impact analysis tools (bounded)

Written 2026-12-16 from existing knowledge. No web research was done for these
tools; anything not re-checked against a primary source is marked UNVERIFIED, including all
license statements. No code from these projects was copied.

## Existing alternatives

| Tool | What it does well | Limits relevant here | License |
|---|---|---|---|
| dependency-cruiser | JS/TS dependency graphs, rule validation, rich resolution (tsconfig, webpack aliases) | Module level only; no symbol-level impact, routes, env or DB; Node toolchain required | MIT (UNVERIFIED) |
| madge | Simple JS/TS module graphs, cycle detection | Module level; resolution relies on bundler-like plugins | MIT (UNVERIFIED) |
| pydeps | Python module dependency graphs | Visualization focus; may import modules to analyse them | BSD (UNVERIFIED) |
| import-linter / grimp | Python import graph with architecture contracts; fast queries of upstream/downstream modules | Module level; no diff awareness, tests or runtime links | BSD-2-Clause (UNVERIFIED) |
| Nx affected | Project-level "affected" sets from git diffs in monorepos | Project granularity; requires Nx workspace configuration | MIT (UNVERIFIED) |
| Turborepo filters | Package-level change filters (`--filter=...[ref]`) | Package granularity; build-tool coupled | UNVERIFIED |
| Bazel `rdeps` | Exact reverse dependencies over declared BUILD graphs | Only as good as BUILD files; requires Bazel adoption | Apache-2.0 (UNVERIFIED) |
| jest `--findRelatedTests` | Test selection from changed files via Jest's resolver | JS only; tests only, no impact report | MIT (UNVERIFIED) |
| pytest-testmon | Test selection from recorded coverage | Needs prior instrumented test runs (executes code) | UNVERIFIED |
| Sourcegraph code intelligence | Precise cross-repository references (SCIP indexes) | Hosted platform; needs indexers per language | UNVERIFIED |
| CodeScene | Behavioural analysis: hotspots, change coupling from history | Commercial service; history-based, not structural | Commercial (UNVERIFIED) |
| Impact-analysis Agent Skills | None known at time of writing | Not searched for this release | UNVERIFIED |

## Remaining gaps that BlastRadius addresses

- Symbol-level and name-level precision across Python and JS/TS in one graph, including
  re-export barrels, workspaces and tsconfig aliases, without installing either toolchain.
- Runtime coupling beyond imports (HTTP routes to clients, SQL tables to models and queries,
  env vars and config keys, deploy artifacts), always labelled as inferred.
- Before/after comparison for implemented changes, with removed entities traced to remaining
  references.
- Proposed changes (files, symbols, prose) as well as implemented ones.
- An evidence-carrying, schema-validated report designed for agents, with explicit coverage,
  uncertainty and a documented, non-probabilistic risk rubric.
- A hostile-repository threat model: no execution, hardened git, sanitized excerpts.

## Deliberately not built

- Test execution or coverage collection (pytest-testmon's approach requires running code).
- History mining (change coupling, hotspots) and any hosted service.
- Type checking or full program analysis; framework semantics beyond common routing patterns.
- Cross-repository consumer discovery.

## Implementation references

Python `ast` module documentation; TypeScript module resolution rules (`baseUrl`, `paths`,
`extends`, ESM `.js` extension mapping) as commonly documented (UNVERIFIED against the current
TypeScript handbook for this release); Node package `exports`/`main` fields; git plumbing
(`diff`, `ls-files`, `ls-tree`, `cat-file --batch`, `rev-parse`, `config --show-scope`).
The Agent Skills specification (agentskills.io) and its reference validator (`skills-ref`), and
the Claude Code, OpenAI Codex and OpenCode skill documentation, checked 2026-12-15, are the
sources for the skill format and install paths.
