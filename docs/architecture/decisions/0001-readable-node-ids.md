# ADR 0001: Readable graph node ids

Status: accepted (2026-12-16)

Context: the report format uses deterministic ids (prefix plus 12 hex characters) for
findings and evidence. Graph nodes are referenced by agents when they map prose to targets.

Decision: graph node ids are readable and deterministic (`file:path`, `sym:path::Name`,
`route:GET /path/{}`, `env:NAME`, `db:table`, `cfg:path#key`, `ext:npm:pkg`). Findings,
evidence, security events, actions and run ids use hashed ids as the report format requires.

Consequences: weaker agents can pass `path::Name` straight back to `--symbol`. Node ids contain
repository paths, which reports contain anyway.
