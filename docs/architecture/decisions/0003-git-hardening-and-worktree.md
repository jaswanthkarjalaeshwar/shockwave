# ADR 0003: Hardened git, and refusing working-tree diffs under repository filters

Status: partly superseded by ADR 0006 (2026-12-16): working-tree comparisons no longer use git
diff at all, so the filter-driver refusal described below was replaced by a structural control.

Context: `git diff` against the working tree may run clean filters, and repository config can
name fsmonitor hooks, pagers, textconv and external diff programs. A cloned repository cannot
ship `.git/config`, but archives, shared folders and compromised machines can.

Decision: every call uses `--no-pager` and `-c` overrides (fsmonitor off, empty hooks dir,
no external diff, no network protocols, no signature display), a minimal environment with
`GIT_CONFIG_NOSYSTEM=1` and `GIT_NO_REPLACE_OBJECTS=1`, and `--no-ext-diff --no-textconv
--ignore-cr-at-eol` on diffs. A preflight inspects repository-scope config: dangerous keys are
reported; `core.worktree` redirects are blocked; a repository-defined filter referenced by
attributes blocks working-tree comparisons unless `--trust-repo-config`. Global (user) config
is trusted as the user's own.

Consequences: `--staged` and `--base/--head` keep working in such repositories. Because system
config is ignored, Git for Windows' system `core.autocrlf` no longer applies, which is why CR
differences at end of line are ignored in diffs.
