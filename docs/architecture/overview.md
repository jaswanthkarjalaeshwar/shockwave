# Architecture overview

```
CLI (cli.py) -> commands.py
  selectors -> gitio.Git (hardened) | diffparse (+ in-memory apply) | fsguard.RepoRoot
  snapshots (snapshot.py): working tree | git revision | git index | overlay
  indexer.build_index: list, classify, read with budgets -> adapters -> per-file facts (cache.py)
  linker.Linker: module resolution + name binding -> graph.Graph (typed nodes and edges)
  changes.py: diff/selection -> changed entities + seeds
  impact.Traversal: two-phase reverse BFS (+ ghost nodes from the "before" graph)
  delta.py, testintel.py, risk.py (assets/risk-rubric.json), proposal.py
  report.Report: envelope, evidence registry, findings, security events -> JSON / render_md
```

## Layers

- Layer A, deterministic core: everything under `skills/blast-radius/scripts/`. Standard library
  only, no LLM, no network, no execution of analysed content.
- Layer B, portable skill: `SKILL.md` plus `references/` loaded on demand.
- Layer C, platform integration: optional `.claude-plugin/marketplace.json`; installation
  helpers in `tools/`. Nothing platform-specific is required at runtime.

## Facts, then graph

Adapters turn one file's content into JSON-serializable facts (symbols with line ranges and
signatures, imports, per-scope references, routes, env reads, SQL tables, config lookups,
dynamic constructs, tests). Facts depend only on path, content and adapter version, so they
are cacheable by content hash. The linker turns the facts of a whole snapshot into a graph:
resolution needs the full file set and the manifests/tsconfigs, which are facts themselves.

For an implemented change the old state is linked a second time with only the changed files'
facts swapped, which yields the before graph cheaply. Entities that exist only in the before
graph become ghost nodes in the after graph, with their incoming edges from unchanged code.

## Edge direction and traversal

Edges point from dependent to dependency. Impact walks incoming edges. Each reached node has a
mode (import, symbol, whole, broken) that decides how far it spreads; see
`references/interpreting-results.md`. Pass 1 uses observed static edges only (direct and
transitive classes); pass 2 adds inferred and runtime-coupling edges (potential runtime class).
BFS gives shortest paths; re-processing only on stronger modes guarantees termination on cycles.

## Decisions

See `docs/architecture/decisions/`.
