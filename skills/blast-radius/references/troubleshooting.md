# Troubleshooting

| Symptom | Cause and remedy |
|---|---|
| `git is not available` (blocked) | Install git, or use `--files`, `--symbol`, `--diff-file`, `--proposal-file`. |
| `not a usable git work tree` | The path is not inside a git repository, or git refused it (for example "dubious ownership"). Fix ownership or use non-git selectors; BlastRadius does not change git settings. |
| `base revision ... not present in this shallow clone` | Deepen history yourself (`git fetch --deepen=200` or `--unshallow`) and re-run. The tool never fetches. |
| `the git directory is redirected outside the repository` (blocked) | `.git` points to a directory outside the analysed folder that is not a linked worktree or submodule. Inspect it; pass `--trust-repo-config` only if you trust that layout. |
| `git reports a work tree outside the analysed directory` | `core.worktree` or a `.git` redirect points elsewhere. Inspect `.git/config`. |
| Security event about a repository filter driver (`flagged`) | Informational: BlastRadius never runs filter drivers; working-tree changes are computed without them. Filtered files (for example LFS) are compared as stored bytes. |
| `refusing to analyse a home directory` | Pass the project folder. `--allow-broad-root` exists for deliberate cases. |
| Status `partial`: file, byte or time budget | Raise `--max-files`, `--max-total-bytes` or `--timeout`, or narrow with `--exclude`. |
| Status `partial`: `--max-depth` | Raise `--max-depth` if deeper dependents matter. |
| Status `partial`: diff hunks did not apply | The diff was made against a different base, or is already partly applied. Hunks are matched exactly; check out the right base, or pass `--change-status` (contradictions are reported as warnings). |
| Status `partial`: files exceed `--max-file-bytes` or could not be parsed | Their imports are unknown; they are listed in `uncertainties`. Raise the cap or fix the file. |
| Exit code 4: `input is not a unified diff` | The `--diff-file` contains no diff headers or hunks (wrong file, PR description, truncated paste). |
| `symbol ... not found` | Use `symbols --query NAME` to find the exact `path::name` (methods are `Class.method`). |
| Empty impact | See "Common surprises" in interpreting-results.md and check `coverage.skipped`. |
| Exit code 2 | Usage error; the message names the problem. Exactly one change selector is required. |
| Exit code 4 | Internal error; re-run with `--debug` and report it with the stack trace (it contains no repository content beyond paths). |

Windows: use `python` or `py -3` if `python3` is missing. Paths with spaces need quotes.
