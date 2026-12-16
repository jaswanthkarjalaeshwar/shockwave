# ADR 0005: Reconstructing the other state for --diff-file

Status: accepted (2026-12-16)

Context: a saved PR diff may or may not already be applied to the working tree, and without
both states removed code cannot be traced.

Decision: hunks are reverse-applied (implemented) or applied (proposed) in memory against the
working tree, with a small offset search and CR-insensitive matching. The direction that
matches decides the status unless `--change-status` overrides it. Files that match neither
way make the run partial and are listed. Nothing is written to disk.

Consequences: diff-file runs get the same before/after analysis as git runs. Diffs made against
a different base degrade to partial results instead of wrong ones.
