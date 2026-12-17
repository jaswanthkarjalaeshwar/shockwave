# Interpreting BlastRadius results

## The graph and its direction

Every edge points from the dependent to the dependency ("src relies on dst"). Impact flows
against the edges. Each edge has a `certainty`:

- `observed`: resolved from source structure (an import statement, a call through an import
  binding, a route decorator, an `os.environ[...]` read, an ORM `__tablename__`).
- `inferred`: matched by name, path or string (HTTP paths to routes, SQL strings to tables,
  config key strings, test naming conventions, literal dynamic imports).

## Impact classes

| Class | Meaning |
|---|---|
| direct | one hop from a changed entity over observed static edges |
| transitive | two or more hops over observed static edges |
| potential_runtime | reachable only through at least one inferred or runtime link (env, config, database, HTTP, dynamic import) |
| external_consumer | published package exports and HTTP routes in the impact set; their users are outside the repository |

## Impact modes (per node)

- `import`: only an import statement is affected (the imported name changed). Does not spread.
- `symbol`: behaviour may change. Spreads to callers and referencing code.
- `whole`: module-level code changed (side effects on import). Spreads to every importer.
- `broken`: something was removed or renamed. Importers fail to load; callers fail.

Name-level precision: if `m.py` changes `f1`, a file that imports only `f2` from `m.py` is not
reported. Module-level side-effect changes are the exception (every importer is reported).
Changes to comments, blank lines and docstrings produce no impact (`cosmetic_only`).

## Change status

- `implemented`: git selectors, or a `--diff-file` whose new side is verified in every file.
- `proposed`: `--files`, `--symbol`, `--proposal-file`, `compare-options` alternatives, or a
  `--diff-file` whose old side is still present in every file.
- `unknown`: mixed or unverifiable (run becomes partial). Verification is per file, exact (no
  fuzz) and anchored like git (a hunk without trailing context must end at end of file); an empty
  hunk side is not evidence. `--change-status` overrides it; contradictions become warnings.

For implemented changes the tool also builds the "before" graph: removed symbols and deleted
or renamed files become ghost nodes so that code still referring to them is reported as broken
(`graph_delta.broken_references`, finding category `broken_reference`).

## Common surprises

- Empty impact for a real change: the change may be cosmetic, in an unsupported language, in an
  excluded path (see `coverage.skipped`), or only used dynamically (see `uncertainties`, which
  lists every non-literal dynamic import in the repository, marked `in_impact_scope` when it
  sits in a changed or impacted file).
- Many potential runtime entries: HTTP path and SQL matching are name-based. Verify the
  highest-risk ones by reading the cited evidence lines.
- A file shows `mode: broken` after a rename: an importer still uses the old path. If the
  importer was updated in the same change, it is not reported.
- `partial` status: read `status.reasons` (file/time/byte budget, `--max-depth`, diff hunks that
  did not apply, missing symbols). Results cover only part of the repository.
- Tests listed under `associated` are linked statically. A link is not proof the test exercises
  the changed behaviour or asserts the right outcome.

## Contract drift and sequencing

`contracts` lists interface changes with `compatibility` (breaking, potentially_breaking,
compatible, informational) and `support`: `supported` items come from parsed structure (Python
signatures, fields, decorators, `__all__`, parsed config keys); `heuristic` items come from
tokens or regular expressions (JS/TS parameters and interface fields, SQL DDL, event naming).
`sequencing` suggests an order of work (compatibility-first, expand/contract, dual-read,
feature flag, provider-first, rollback). Both are advisory; nothing is applied automatically.

## Proposal mode

`--proposal-file` tokenizes the text and matches exact paths, `path::name` targets, symbol
names (distinctive names or names in backticks), `METHOD /path` routes, UPPER_CASE env vars,
"X table" phrases and configuration keys. Matches with strength 4 or more drive the impact
run; all candidates are listed under `proposal.candidates`. Confirm the targets with the user
and re-run with `--symbol` or `--files` for a precise answer.
