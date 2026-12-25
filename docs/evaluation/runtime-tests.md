# Live tests in agent hosts

The unit suite runs the scripts directly. These tests ask a real coding agent an ordinary question in a throwaway folder where only this skill is installed, and check three things: did the agent pick the skill without being told to, did it run the bundled script, and is the answer right. Expected values come from a direct run of the script on the same input.

Question asked (the skill is not named):

> What might my uncommitted change to services/core/users.py break? Tell me what depends on it directly and indirectly, which tests I should run, and how risky the change is.

Expected: `create_user` gained a required parameter in a copy of `fixtures/polyglot`: three direct files, four possible runtime links (a dynamic import and callers of `POST /api/users`), one breaking contract change, `tests/test_users.py` to update, risk band elevated at 10 of 29 points.

## Results (23 December 2026, Windows 11)

| Host | Version | Model | Picked the skill by itself | Correct answers | Time per run |
|---|---|---|---|---|---|
| Codex, default settings | CLI 0.180.0-alpha.5.1 | account default | 1 of 3 | 3 of 3 (2 from its own reading of the code) | 74 to 108 s |
| Codex with `omit_skill_descriptions = false` | CLI 0.180.0-alpha.5.1 | account default | 2 of 2 | 2 of 2 | 74 to 76 s |
| Codex, asked by name (`$shockwave`) | CLI 0.180.0-alpha.5.1 | account default | not applicable | 1 of 1 | 63 s |
| OpenCode | 2.2.7 | `opencode/deepseek-v4.1-flash-free` | 1 of 1 | 1 of 1 | 56 s |

`python3` does not exist on this machine, so every run used the documented fallback to `python`. Codex ran with the `workspace-write` sandbox.

## Not covered

* Claude Code: no live run yet, because its command line was not logged in on the test machine. The install from the README was tried on 24 December 2026 with version 2.1.287 and a configuration folder of its own: adding `jaswanthkarjalaeshwar/shockwave`, installing `shockwave@shockwave-skills` and removing it all worked, and Claude Code listed the skill as `shockwave:shockwave`.
* Codex and OpenCode on macOS and Linux, and other models.
* How often the skill is picked for questions it should ignore (`evals/activation/` holds the cases; they have not been run in a live host).

## Why Codex sometimes skips it

Codex 0.176 and later shows its model only the names of skills, not what they do, and "shockwave" does not say "impact analysis". Two ways around it: type `$shockwave`, or let Codex show descriptions by adding this to `~/.codex/config.toml`:

```toml
[features]
omit_skill_descriptions = false
```

An optional `agents/openai.yaml` file with a short description was tried as well and made no difference (0 of 2), so the skill does not ship one.
