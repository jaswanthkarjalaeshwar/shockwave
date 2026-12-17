# ADR 0006: Working-tree diffs computed in Python

Status: accepted (2026-12-16), supersedes the filter part of ADR 0003

Context: the independent review showed that predicting whether git applies a repository filter
driver (untracked `.gitattributes`, case-sensitive filter names, large attribute files, nested
attribute files, `.git/info/attributes`) is fragile; in three cases the repository's clean
command ran during `--worktree` and `--unstaged` while the report said "neutralized".

Decision: for `--worktree` and `--unstaged`, no git command reads working-tree content. The base
side comes from `git ls-files -s -z` or `git ls-tree` and raw blobs from `git cat-file --batch`
(no `--filters`, no `--textconv`); working-tree files are read through the path guard; untracked
files come from `git ls-files --others --exclude-standard -z`. A file is modified when its blob
id differs and its content still differs after CRLF normalization. Hunks are computed with
`difflib` (zero context); exact and 50%-similarity renames are detected in Python. `git
check-attr` only annotates filtered paths. The config preflight stays as defence in depth and
reports filters as `flagged`.

Consequences: filter drivers cannot run in any mode. File mode (permission) changes are not
detected in these two modes, and filtered files are compared as stored bytes; both are noted in
the report. `--staged` and `--base/--head` still use `git diff`, which compares stored objects.
