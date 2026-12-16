# Compatibility

Labels: Tested, Specification-compatible, Documented but untested, Partially supported,
Unsupported, Unknown. "Tested" means an actual run with the stated versions on the stated date.

## Agents

| Runtime | Status | Evidence |
|---|---|---|
| Direct CLI, Windows 11, Python 3.14.4, git 2.51 | Tested | Full suite, 2026-12-16 (see PROGRESS.md) |
| Direct CLI, Windows 11, Python 3.13.14, git 2.51 | Tested | Full suite, 2026-12-16 |
| Direct CLI, Linux and macOS, Python 3.10 to 3.14 | Documented but untested | CI matrix defined; CI has not run (no remote) |
| Claude Code | Documented but untested | SKILL.md follows the Agent Skills spec; install path `.claude/skills/` |
| OpenAI Codex (CLI, IDE) | Documented but untested | Install path `.agents/skills/`; implicit selection may need `omit_skill_descriptions = false` |
| OpenCode | Documented but untested | Reads `.opencode/skills/`, `.claude/skills/`, `.agents/skills/` |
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
