# Runtime tests in agent hosts

These are live runs of the installed skill inside real agent hosts, as opposed to the unit and integration suite, which exercises the scripts directly. Each run used a throwaway git repository made from `fixtures/polyglot`, with the skill installed by `tools/install_skill.py --scope project --yes` for both Claude Code and Codex (OpenCode reads either folder).

The change under test, left uncommitted in the working tree: `services/core/users.py` changed `create_user(name, email)` to `create_user(name, email, role)`, a new required positional parameter.

Prompt used for every host. It does not name the skill, so each run tests activation as well as execution:

> What might my uncommitted change to services/core/users.py break? Tell me what depends on it directly and indirectly, which tests I should run, and how risky the change is.

Expected values, taken from a direct `analyze --unstaged --deterministic` run of the same repository: status complete in full mode; 3 direct files (`services/api/app.py`, `services/core/__init__.py`, `tests/test_users.py`); 4 potential runtime files (`services/core/plugins.py` through a dynamic import, `web/src/api/client.ts` and `worker/report.py` through `POST /api/users`, `web/src/index.ts`); one breaking contract change on `create_user`; `tests/test_users.py` may need updating; risk band elevated at 10 of 29 points.

## Results (2026-12-16, Windows 11)

| Host | Version | Model | Activation | Execution | Answer | Duration |
|---|---|---|---|---|---|---|
| OpenCode | 2.2.7, `opencode run --format json --auto` | `opencode/deepseek-v4.1-flash-free` | Implicit: the model called the `skill` tool with id `blast-radius` | Ran `capabilities`, then `analyze --worktree --json-out <temp file>` | All direct and runtime dependents, the breaking change and the elevated band, each with evidence ids; its own reading of the callers was labelled as inference | 39 s |
| Codex | CLI 0.178.0-alpha.5, `codex exec --ephemeral -s workspace-write --json` | Account default (not reported in the event stream) | Implicit: read `.agents/skills/blast-radius/SKILL.md` | `python3` failed, fell back to `python -I`; ran `capabilities`, then `analyze --worktree --detail full --json-out <temp file>` | All direct and runtime dependents, the breaking change and the elevated band (10 of 29 points), each with evidence ids | 55 s |
| Claude Code | standalone CLI 2.1.287 | none | Not run | The CLI on this machine was not logged in | None | n/a |

Both runs chose `--worktree` rather than `--unstaged`; for an uncommitted edit to a tracked file the two give the same impact. Both agents read a few source files afterwards to explain how the callers would fail, which is the intended split: the report supplies the facts, the agent adds labelled inference.

## Not covered

- Claude Code, until a logged-in CLI or a desktop session is used.
- macOS and Linux hosts, and models other than the two listed.
- Explicit invocation (`/blast-radius`, `$blast-radius`, `@blast-radius`); both successful runs activated implicitly.
- Activation precision: the negative examples in `evals/activation/` were not run in a live host.
