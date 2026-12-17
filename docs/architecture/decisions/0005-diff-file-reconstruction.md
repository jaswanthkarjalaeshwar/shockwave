# ADR 0005: Reconstructing the other state for --diff-file

Status: accepted (2026-12-16)

Context: a saved PR diff may or may not already be applied to the working tree, and without
both states removed code cannot be traced.

Decision (revised after the independent review): each file is verified separately. A hunk side
counts as evidence only when it is non-empty, matches exactly at its stated position (no fuzz,
CR-insensitive) and respects git-style anchoring (a hunk with less trailing than leading context
must end at end of file; less leading than trailing, start at the beginning). Files whose new
side is present are applied; files whose old side is present are not applied; both or neither
make that file ambiguous or mismatched and it is excluded (partial). The other state is rebuilt
with exact application. An explicit `--change-status` wins; contradictions become warnings.
`compare-options` treats every alternative as proposed unless told otherwise. Input that is not
a unified diff fails (exit 4); hunks whose counts do not match their headers are excluded
(partial). Nothing is written to disk.

Consequences: diff-file runs get the same before/after analysis as git runs. Diffs made against
a different base degrade to partial results instead of wrong ones.
