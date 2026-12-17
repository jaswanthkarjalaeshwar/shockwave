# BlastRadius

BlastRadius is an Agent Skill for change-impact analysis. Given a repository and a change
(uncommitted work, a commit range, a saved PR diff, named files or symbols, or a written
proposal), it reports what could break, why, how far the effect spreads, and what to test,
with evidence for every claim.

It targets Python and JavaScript/TypeScript repositories and runs entirely offline on the
Python standard library.

## Why install it instead of asking your agent

An agent asked "what might this break?" reads a handful of files and guesses. BlastRadius
gives it a deterministic answer to start from:

- A typed dependency graph of the whole repository: imports resolved through `src/` layouts,
  namespace packages, `tsconfig` paths with `extends`, npm/yarn/pnpm workspaces, re-export
  barrels and CommonJS; calls bound through import aliases; routes, environment variables,
  configuration keys, database tables, tests and deploy artifacts.
- Name-level precision: changing `f1` does not flag files that import only `f2`; comment-only
  edits produce no impact; removed or renamed code is traced to everything that still uses it.
- Separation of what was observed (an import, a call) from what was inferred (an HTTP path
  that matches a route, a SQL string that names a table), and explicit uncertainty for dynamic
  imports, reflection and dependency injection.
- The same result every run (`--deterministic`), a versioned JSON schema, and a risk rubric
  whose every point cites evidence.

It never runs repository code, tests, hooks or package scripts, and it hardens every git call
against malicious repository configuration.

## Install

The skill is the folder `skills/blast-radius/`. Copy it (do not symlink on Windows) into the
skill directory your agent reads:

| Agent | Project scope | User scope |
|---|---|---|
| Claude Code | `.claude/skills/blast-radius/` | `~/.claude/skills/blast-radius/` |
| OpenAI Codex | `.agents/skills/blast-radius/` | `~/.agents/skills/blast-radius/` |
| OpenCode | `.opencode/skills/blast-radius/` (also reads the two above) | `~/.config/opencode/skills/blast-radius/` |

Claude Code and Codex read different directories, so using both needs two copies. On Windows
the user paths are under `%USERPROFILE%`.

From a clone of this repository, the bundled installer prints a plan and changes nothing
without `--yes`; it never edits agent configuration and refuses to overwrite a different copy:

```
python tools/install_skill.py --agent claude-code --scope user --yes
python tools/install_skill.py --agent codex --scope project --project-dir path/to/project --yes
```

With the `skills` CLI (pin a commit):

```
npx skills add <owner>/blast-radius@<commit-sha> --skill blast-radius -a claude-code codex opencode --copy
```

As a Claude Code plugin: `claude plugin marketplace add <owner>/blast-radius@<commit-sha>`, then
`claude plugin install blast-radius@blast-radius-skills`.

Requirements: Python 3.10 or newer. git is optional; without it the git-based selectors are
unavailable and the skill says so.

Uninstall: delete the copied `blast-radius` folder, or
`python tools/install_skill.py --agent <agent> --scope <scope> --uninstall --yes`.

## Use

Ask in plain language, for example "what might my uncommitted changes break?", "analyze the
impact of this PR against main", "which modules depend on `create_user`?", "what should I test
after changing the users table?". Explicit invocation: `/blast-radius` in Claude Code,
`$blast-radius` in Codex, `@blast-radius` in OpenCode. Codex 0.176+ hides skill descriptions by
default (`omit_skill_descriptions = false` under `[features]` restores them), so explicit
invocation is the reliable route there.

The analyzer also works without an agent:

```
python3 -I skills/blast-radius/scripts/blast_radius.py capabilities --repo .
python3 -I skills/blast-radius/scripts/blast_radius.py analyze --repo . --worktree
python3 -I skills/blast-radius/scripts/blast_radius.py analyze --repo . --base main --merge-base --json-out /tmp/br.json
python3 -I skills/blast-radius/scripts/blast_radius.py analyze --repo . --diff-file pr.diff
python3 -I skills/blast-radius/scripts/blast_radius.py analyze --repo . --symbol src/billing.py::charge --symbol-change signature
python3 -I skills/blast-radius/scripts/blast_radius.py dependents --repo . --target src/auth/session.ts::createSession
python3 -I skills/blast-radius/scripts/blast_radius.py symbols --repo . --query create_user
python3 -I skills/blast-radius/scripts/blast_radius.py analyze --repo . --staged --fail-on elevated
python3 -I skills/blast-radius/scripts/blast_radius.py compare-options --repo . --option A=plan-a.diff --option B=plan-b.diff
```

Exit codes: 0 report, 1 `--fail-on` gate tripped, 2 usage error, 3 blocked (report explains),
4 internal failure.

## Example output

From `fixtures/polyglot` after adding a required keyword argument to `create_user`
(`analyze --worktree`, trimmed):

```
**Status:** complete | **Mode:** full | **Change:** worktree (implemented) | **Risk:** elevated (9/29 points, a prioritization aid, not a probability)

### Direct: 3 file(s)
- `services/api/app.py`, depth 1: `services/api/app.py::post_user calls services/core/users.py::create_user` [E-20dee1743661]
- `services/core/__init__.py`, depth 1: `services/core/__init__.py imports services/core/users.py` [E-65fa389f2c61]
- `tests/test_users.py` (test), depth 1: `tests/test_users.py imports services/core/users.py` [E-624675a6699c]

### Potential runtime (inferred or runtime links): 4 file(s)
- `services/core/plugins.py`, depth 1: `services/core/plugins.py imports services/core/users.py (inferred)`
- `web/src/api/client.ts`, depth 3: `... route:POST /api/users is served by services/api/app.py::post_user;
  web/src/api/client.ts::createUser consumes route:POST /api/users (inferred)`

### External consumers (cannot be verified locally): 2 surface(s)
- package export `create_user`: re-exported by services/core/__init__.py in the published Python package acme-service
- http route `POST /api/users`: HTTP route; clients outside this repository cannot be enumerated

Critical paths with no discoverable test:
- `route:POST /api/users` (HTTP route)

Suggested commands (advisory; BlastRadius did not run them, and running them executes repository code):
python -m pytest tests/test_users.py
```

The JSON report (`--format json` or `--json-out`) carries the same content plus evidence
entries with sanitized excerpts, coverage, the before/after graph delta, contract drift items
(each marked supported or heuristic), advisory sequencing and the risk factors.
Its schema is `skills/blast-radius/assets/schemas/report.schema.json`.

## Permissions it needs

Read access to the repository you name; permission to run `python` (and `git`, if you use git
selectors). It writes only to the output and cache paths you pass. No network access.

## Security and privacy

- Reads only the named repository; refuses home directories and filesystem roots; never
  follows symlinks or junctions; skips `.env` files and key material; caps file sizes.
- git runs with fsmonitor, hooks, external diff, textconv, pagers and network protocols
  disabled, and never reads working-tree content: working-tree changes are computed in Python
  from raw blobs, so repository filter drivers cannot run.
- Report excerpts are sanitized (hidden and control characters removed, secrets redacted,
  240-character cap) and marked untrusted. Instruction-like text in analysed code is flagged
  and ignored. This detection is heuristic; the structural control is that the tool cannot act
  on content.
- No telemetry, no uploads. Reports contain repository-relative paths, names, short excerpts
  and content hashes; hashes and metadata can still reveal information, so treat reports as
  you would the repository.

Details: [docs/security/threat-model.md](docs/security/threat-model.md) and [SECURITY.md](SECURITY.md).

## Limitations

- Python analysis uses `ast`; JavaScript/TypeScript analysis uses a tokenizer and is heuristic
  (no type checker). Other languages are reported as unsupported.
- Runtime links (HTTP, SQL, configuration keys, naming conventions) are inferred by matching.
- Reflection, dependency injection and computed dynamic imports are reported, not resolved.
- External consumers of published packages and routes cannot be seen.
- A linked test is not evidence the test is adequate. The risk band is a prioritization aid.

## Compatibility

Direct CLI use is tested on Windows 11 with Python 3.13 and 3.14. Claude Code, Codex and
OpenCode are documented but not yet tested with a live agent run. See
[COMPATIBILITY.md](COMPATIBILITY.md). CI is defined in `.github/workflows/ci.yml` but has not
run (no remote yet).

## Development

```
python -m unittest discover -s tests -t . -v
python tools/validate_skill.py && python tools/security_lint.py && python tools/check_stdlib_only.py && python tools/scan_secrets.py
python tools/package_skill.py
```

See [CONTRIBUTING.md](CONTRIBUTING.md), [PROGRESS.md](PROGRESS.md) and [ROADMAP.md](ROADMAP.md).

## License

MIT. See [LICENSE](LICENSE).
