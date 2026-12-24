# shockwave

Know what a code change can break before you merge it.

## What it does

You change some code. shockwave tells you what else depends on it and what you should test. It answers four questions in plain words:

* What could break
* Why it could break
* How far the effect spreads
* What to test before you merge

It reads your repository on your own machine and builds a map of how the code fits together. Imports and calls and HTTP routes and environment variables and config keys and database tables and tests all go on that map. Then it walks the map backwards from your change.

Every claim in the report points to the exact file and line that backs it up. You can check it yourself instead of trusting a guess.

It works as a skill inside your coding agent and as a normal command line tool. It runs offline and needs nothing but Python.

## Why I built it

Coding agents change code fast. They read a few files and edit them. They rarely see everything else that depends on the code they just touched. A renamed function or a new required parameter can break a module the agent never opened.

I want to know what to test before I merge and not after something breaks. A good answer to that question comes from the structure of the code. Guessing from file names is not enough.

I also believe a tool should keep what it saw apart from what it inferred. An import is a fact. A URL string that looks like one of your routes is a good hint but still a hint. shockwave labels every link as observed or inferred and tells you what it could not see.

And repositories can be hostile. A tool that analyses code should never run that code. shockwave parses files and never executes them.

## Who it is for

* Developers who review changes made by coding agents
* Teams who want a quick impact check on every pull request
* Anyone who has to change shared code and wants to know who else uses it

## What you get

A short report on screen and a full JSON report when you want one. This excerpt comes from a real run on the sample repository in `fixtures/polyglot` after I added a required keyword argument to `create_user`:

```text
**Status:** complete | **Mode:** full | **Change:** worktree (implemented) | **Risk:** elevated (10/29 points, a prioritization aid, not a probability)

### Direct: 3 file(s)
- `services/api/app.py`, depth 1: `services/api/app.py::post_user calls services/core/users.py::create_user` [E-20dee1743661]
- `services/core/__init__.py`, depth 1: `services/core/__init__.py imports services/core/users.py` [E-65fa389f2c61]
- `tests/test_users.py` (test), depth 1: `tests/test_users.py imports services/core/users.py` [E-624675a6699c]

### Potential runtime (inferred or runtime links): 4 file(s)
- `services/core/plugins.py`, depth 1: `services/core/plugins.py imports services/core/users.py (inferred)` [E-c39dab19a53d]
- `web/src/api/client.ts`, depth 3: `... route:POST /api/users is served by services/api/app.py::post_user;
  web/src/api/client.ts::createUser consumes route:POST /api/users (inferred)` [E-20dee1743661, E-60fb476fb5a1, E-cec36ac4c294]

### External consumers (cannot be verified locally): 2 surface(s)
- package export `create_user`: re-exported by services/core/__init__.py in the published Python package acme-service [E-62d6bf97464b]
- http route `POST /api/users`: HTTP route; clients outside this repository cannot be enumerated [E-1a45fdee70c0]

Critical paths with no discoverable test:
- `route:POST /api/users` (HTTP route)

Suggested commands (advisory; shockwave did not run them, and running them executes repository code):
python -m pytest tests/test_users.py
```

* Direct means one step away over links seen in the code. Transitive means further away.
* Potential runtime means the link was inferred from things like HTTP paths or SQL table names or dynamic imports.
* External consumers are published package exports and HTTP routes whose users live outside your repository.
* Every line ends with evidence ids. Each id resolves to an exact file location in the JSON report.
* The risk band is a way to sort work by priority. It is not a probability of failure.
* Test commands are suggestions. shockwave never runs them.

## Install

shockwave is one folder: `skills/shockwave`. It needs Python 3.10 or newer. Git is optional and unlocks the git based inputs.

| Agent | For one project | For all your projects |
|---|---|---|
| Claude Code | `.claude/skills/shockwave/` | `~/.claude/skills/shockwave/` |
| Codex | `.agents/skills/shockwave/` | `~/.agents/skills/shockwave/` |
| OpenCode | `.opencode/skills/shockwave/` | `~/.config/opencode/skills/shockwave/` |

OpenCode also reads the Claude Code and Codex folders. On Windows `~` is your user folder.

Pick one way:

* Copy `skills/shockwave` into a folder from the table.
* Run the installer from a clone of this repository. It prints a plan first and copies only when you add `--yes`. It never edits your agent settings.
* Use the skills CLI: `npx skills add jaswanthkarjalaeshwar/shockwave --skill shockwave`
* Use the Claude Code plugin route: `claude plugin marketplace add jaswanthkarjalaeshwar/shockwave` and then `claude plugin install shockwave@shockwave-skills`

```
python tools/install_skill.py --agent claude-code --scope user --yes
python tools/install_skill.py --agent codex --scope project --project-dir . --yes
```

Claude Code and Codex read different folders. To use both install it once for each.

To remove it delete the copied folder or run `python tools/install_skill.py --agent <agent> --scope <scope> --uninstall --yes`.

## Use it

Just ask your agent:

* "What might this change break?"
* "Analyze the impact of this PR."
* "Which modules depend on create_user?"
* "What should I test after changing the users table?"

Or call the skill by name: `/shockwave` in Claude Code or `$shockwave` in Codex or `@shockwave` in OpenCode. 

Newer Codex versions see only the name of a skill and not what it does. So Codex may skip shockwave when you just ask a question. Type `$shockwave` or let Codex read descriptions with this setting in `~/.codex/config.toml`:

```toml
[features]
omit_skill_descriptions = false
```

You can also run it yourself. Use `python3` or `python` or `py -3` depending on your system:

```
python3 -I skills/shockwave/scripts/shockwave.py capabilities --repo .
python3 -I skills/shockwave/scripts/shockwave.py analyze --repo . --worktree
python3 -I skills/shockwave/scripts/shockwave.py analyze --repo . --base main --merge-base --json-out report.json
python3 -I skills/shockwave/scripts/shockwave.py analyze --repo . --diff-file pr.diff
python3 -I skills/shockwave/scripts/shockwave.py analyze --repo . --symbol src/billing.py::charge --symbol-change signature
python3 -I skills/shockwave/scripts/shockwave.py dependents --repo . --target src/auth/session.ts::createSession
python3 -I skills/shockwave/scripts/shockwave.py symbols --repo . --query create_user
python3 -I skills/shockwave/scripts/shockwave.py compare-options --repo . --option A=plan-a.diff --option B=plan-b.diff
```

| Command | What it does |
|---|---|
| `analyze` | Full impact report for one change |
| `dependents` | Everything that depends on a file or a function |
| `symbols` | Finds where a name is defined so you can point at it |
| `compare-options` | Puts alternative diffs side by side. A smaller diff is not automatically lower risk |
| `graph` | Exports the whole dependency map as JSON |
| `capabilities` | Shows what the tool can do on this machine |

Handy options: `--critical "src/payments/**"` marks paths that matter most. `--exclude` skips paths. `--max-depth` limits how far it walks. `--fail-on elevated` fails a CI step at that risk band. `--deterministic` gives identical output on every run. `--cache-dir` keeps an optional cache outside your repository.

Markdown goes to the screen by default. `--format json` prints the full report. `--json-out` and `--md-out` write files and never overwrite one unless you add `--overwrite`. The JSON follows a versioned schema in `skills/shockwave/assets/schemas/report.schema.json` and every field is explained in `skills/shockwave/references/output-contract.md`.

Exit codes: 0 means a report was produced. 1 means a gate you asked for failed. 2 means a usage error. 3 means something was refused for safety and the report says why. 4 means the input was unusable.

## What it can read

Changes:

* Uncommitted work including new files with `--worktree`
* Staged or unstaged changes with `--staged` and `--unstaged`
* A branch or pull request with `--base main --merge-base`
* A saved diff with `--diff-file`. It checks each file to see whether the diff is already applied.
* Planned edits to files or functions with `--files` and `--symbol`
* A plan written in plain language with `--proposal-file`. It only matches names and paths. It does not interpret the text.

Languages and files:

* Python is parsed with the standard library parser. It covers imports and calls and classes and routes from Flask and FastAPI and Django.
* JavaScript and TypeScript are read with a small tokenizer. It covers imports and exports and CommonJS and tsconfig path aliases and npm and yarn and pnpm workspaces and Express and Next.js routes.
* Config and data files: JSON and TOML and INI keys and `.env` templates and SQL schema changes and Prisma models and Dockerfiles and GitHub workflows and package manifests.

## What it looks for

* Code that still uses something you removed or renamed
* Callers of a function whose parameters changed
* Changes to public contracts like routes and config keys and database columns and data models
* Tests linked to the change and tests that may need updating
* Important code that no test seems to reach
* Dynamic imports and reflection that limit what any static tool can know
* A safer order for risky changes like database migrations and renamed settings

## How it decides

* An import or a call it can resolve is a fact. It is marked observed.
* A match by name like an HTTP path or a SQL table or a config key is marked inferred.
* A Python package that sits outside the usual folders is found by its name and marked inferred. If two packages share the name you get a warning and not a guess.
* A comment or docstring edit has no impact. Changing one function does not flag files that only import a different one.
* Removed code is traced to everything that still refers to it.
* The risk band comes from a published rubric in `skills/shockwave/references/risk-rubric.md`. Every point cites evidence.

## Privacy and safety

* Everything runs on your machine. No network. No telemetry. No uploads.
* It reads only the repository you name. It refuses your home folder and never follows links out of the repository.
* It never reads `.env` files or key files or credential folders like `.ssh` and `.aws`.
* It never runs your code or your tests or your git hooks. Git is used only to read stored history and file lists. Git never touches your working files so filter programs from a hostile repository cannot run.
* Secrets in quoted lines are masked before they reach a report. Masking is best effort.
* Text inside your code is treated as data. If a comment tries to give the agent instructions shockwave flags it and does nothing with it.

## Limits

* Python and JavaScript and TypeScript only. Other languages show up as unsupported.
* JavaScript and TypeScript support works on tokens and not on a type checker so it can miss things.
* Links found by matching names can be wrong. They are labelled inferred.
* Dynamic imports and reflection and dependency injection are reported and not resolved.
* It cannot see users of your published packages or your HTTP API outside the repository.
* A linked test is not proof that the test checks the right thing.
* In working tree mode it does not notice permission changes on files.

## Tested on

* Windows 11 with Python 3.13 and 3.14: the full suite of 116 tests passes.
* OpenCode 2.2.7: a live run on 23 December 2026 passed. The agent picked the skill on its own.
* Codex CLI 0.180: every answer was right. With default settings Codex picked the skill on its own in only 1 of 3 runs. With the setting above it did so in 2 of 2. Details are in `docs/evaluation/runtime-tests.md`.
* Claude Code: not tested live yet.
* Linux and macOS and Windows in CI: the GitHub Actions workflow passes on Ubuntu with Python 3.10 and 3.12 and 3.14 and on macOS and Windows with Python 3.13.

## Status

Early release: version 0.1.0. An independent review found two critical and two high issues. All of them are fixed with regression tests and a second review confirmed the fixes. The review is in `docs/review/`. Expect rough edges and tell me about them.

## For developers

* Skill folder: `skills/shockwave` with `SKILL.md` and the entry script `scripts/shockwave.py`
* Tests: `python -m unittest discover -s tests -t .`
* Repository checks: `python tools/validate_skill.py` plus the other scripts in `tools/`
* Design notes: `docs/architecture/` and the threat model in `docs/security/threat-model.md`

## Contributing

Issues and pull requests are welcome. Read `CONTRIBUTING.md` first. Please never attach private code or real secrets. Report security problems privately as described in `SECURITY.md`.

## License

MIT. See `LICENSE`.
