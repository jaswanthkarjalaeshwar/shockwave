# ADR 0004: stdin for git cat-file --batch

Status: accepted (2026-12-16)

Context: the subprocess policy says subprocesses get no stdin. Reading many blobs at a revision
efficiently needs `git cat-file --batch`, which reads object names from stdin.

Decision: the single subprocess wrapper accepts optional input bytes. Only `gitio` uses it, and
only with object ids or `rev:path` names that the tool generated from listings; it never passes
analysed content. All other calls get `DEVNULL`.

Consequences: one process per revision instead of one per file; output is still byte-capped.
