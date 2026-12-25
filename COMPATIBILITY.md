# Compatibility

Labels: Tested, Specification-compatible, Documented but untested, Partially supported,
Unsupported, Unknown. "Tested" means an actual run with the stated versions on the stated date.

## Agents

| Runtime | Status | Evidence |
|---|---|---|
| Direct CLI, Windows 11, Python 3.14.4, git 2.51 | Tested | Full suite, 2026-12-16 (see PROGRESS.md) |
| Direct CLI, Windows 11, Python 3.13.14, git 2.51 | Tested | Full suite, 2026-12-16 |
| Direct CLI, Ubuntu (Python 3.10, 3.12, 3.14), macOS and Windows (Python 3.13) | Tested | GitHub Actions CI run 50030435434 on 2026-12-17: lint, tests and packaging all passed |
| Claude Code | Install tested, no live run | SKILL.md follows the Agent Skills specification; folder `.claude/skills/`, `/shockwave` invokes it by name. Installing it from GitHub as a plugin works and Claude Code lists the skill (version 2.1.287, 2026-12-24). No live run yet: its command line was not logged in on the test machine |
| OpenAI Codex | Tested | CLI 0.180.0-alpha.5.1, Windows 11, account default model, 2026-12-23. Picked by itself in 1 of 3 runs with default settings, 2 of 2 with `omit_skill_descriptions = false`; `$shockwave` always works. Folder `.agents/skills/`. [Live tests](docs/evaluation/runtime-tests.md) |
| OpenCode | Tested | 2.2.7, Windows 11, `opencode/deepseek-v4.1-flash-free`, 2026-12-23. Picked by itself; `@shockwave` invokes it by name. Reads `.opencode/skills/`, `.claude/skills/` and `.agents/skills/`. [Live tests](docs/evaluation/runtime-tests.md) |
| Pi, Oh My Pi, T3 Code, Cursor, Gemini CLI, GitHub Copilot, Cline, Roo Code | Specification-compatible (untested) | Standard SKILL.md only; no adapters or install guides |
| Agents without shell access | Partially supported | Advisory mode only: guidance from the references, no analysis |

`tools/validate_skill.py` mirrors the reference validator's checks (allowed keys, name rules,
length limits); `skills-ref` itself was not run.

## Platforms and languages

| Item | Status |
|---|---|
| Python 3.10 to 3.12 | Documented but untested locally (grammar checked with `feature_version=(3, 10)`) |
| Python 3.13, 3.14 | Tested |
| Python 3.10 TOML parsing | Partially supported: `pyproject.toml` via a small fallback parser; other TOML files skipped with a note |
| Python repositories | Supported (ast) |
| JavaScript / TypeScript repositories | Partially supported (tokenizer heuristics, no type checker) |
| Other languages | Unsupported (listed in `coverage.unsupported`) |
| Symlinked installs on Windows | Unknown; copy the folder instead |
