# Roadmap

Order reflects priority. Nothing here is implemented unless PROGRESS.md says so.

## Next

1. Independent review (correctness, security, portability, documentation) of the 0.1.0 tree.
2. Live agent runs on Claude Code, Codex and OpenCode to move COMPATIBILITY.md entries to Tested;
   execute the activation and workflow evaluations in `evals/`.
3. CI run on Linux and macOS, Python 3.10 to 3.14, once a remote exists.
4. Contract drift depth: request/response contracts derived from route handler signatures,
   JavaScript auth middleware detection, Alembic and Django migration operations.

## Later (P2)

- Express mount prefix composition across files; NestJS module routing.
- YAML configuration keys; GraphQL and protobuf schemas.
- Method-level granularity for JavaScript classes.
- Additional language adapters (Go, Java) behind the same fact interface.
- OpenTelemetry-style export of the graph for other tools.

## Not planned

- Executing tests or repository code (BlastRadius suggests commands; running them is the
  user's decision).
- Network access, hosted services, dashboards or telemetry.
- Claims of "complete" impact for dynamic or reflective code.
