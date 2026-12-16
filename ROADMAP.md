# Roadmap

Order reflects priority. Nothing here is implemented unless PROGRESS.md says so.

## Next (P1)

1. Contract drift section: Python signature drift (supported), JS export parameter drift
   (heuristic), routes, config keys, env vars, DB schema columns, Pydantic/dataclass/TS
   interface fields, auth decorator removal; each item marked supported or heuristic.
2. Advisory sequencing: compatibility-first ordering for public contract changes,
   expand/contract for schema changes, dual-read for config/env renames, feature-flag
   suggestion for wide runtime impact, provider-before-consumer topological order.
3. `compare-options`: alternative implementations as diff files compared by changed nodes,
   direct/transitive impact, contract changes, uncertainty and risk band.
4. Live agent runs on Claude Code, Codex and OpenCode to move COMPATIBILITY.md entries to Tested.

## Later (P2)

- Express mount prefix composition across files; NestJS module routing.
- Alembic and Django migration operations as schema changes.
- YAML configuration keys; GraphQL and protobuf schemas.
- Method-level granularity for JavaScript classes.
- Additional language adapters (Go, Java) behind the same fact interface.
- OpenTelemetry-style export of the graph for other tools.

## Not planned

- Executing tests or repository code (BlastRadius suggests commands; running them is the
  user's decision).
- Network access, hosted services, dashboards or telemetry.
- Claims of "complete" impact for dynamic or reflective code.
