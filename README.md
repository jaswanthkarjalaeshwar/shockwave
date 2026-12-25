# shockwave

Know what a code change can break before it breaks.

## What it is

Software is made of many parts that lean on each other. Change one part and another part can break. Often it is a part nobody thought of.

Think of a house. Before you take out a wall you want to know what it holds up. shockwave answers that question for code:

* What could break
* Why it could break
* How far the effect spreads
* What to test first

It reads your project and draws a map of what uses what. Then it starts at your change and follows the map to everything that depends on it. It only reads. It never runs your code and never changes it.

```mermaid
flowchart LR
    A["You change the function create_user"] --> B["The server code that calls it"]
    A --> T["The test that checks it"]
    B --> C["The web address the server offers"]
    C --> D["The web page that uses that address"]
    C --> E["The nightly report that uses it too"]
```

Some words here may be new to you. They are explained under [Words used here](#words-used-here). If you are here for the commands and the details then jump to [For technical readers](#for-technical-readers).

## Example

The sample project in `fixtures/polyglot` has a function that creates a user. I changed one line of it. Now everyone who calls it must also name a `role`. Then I asked "What might this change break?"

This is real output. I left out some lines and cut the long ones.

```text
### Direct: 3 file(s)
- `services/api/app.py`, depth 1: `services/api/app.py::post_user calls ...
- `services/core/__init__.py`, depth 1: ...
- `tests/test_users.py` (test), depth 1: ...

### Potential runtime (inferred or runtime links): 4 file(s)
- `services/core/plugins.py`, depth 1: ...
- `web/src/api/client.ts`, depth 3: ...
- `worker/report.py`, depth 3: ...
- `web/src/index.ts`, depth 4: ...

### External consumers (cannot be verified locally): 2 surface(s)
- http route `POST /api/users`: HTTP route; clients outside this repository ...

Critical paths with no discoverable test:
- `route:POST /api/users` (HTTP route)

Suggested commands (advisory; shockwave did not run them ...
python -m pytest tests/test_users.py
```

In plain words:

| The report says | That means |
|---|---|
| `Direct: 3 file(s)` | Three files use the changed code directly. Look at these first |
| `Potential runtime: 4 file(s)` | Four more files are probably affected. One of them is the web page that reaches the function through a web address |
| `External consumers: 2 surface(s)` | People outside this project may use it too. shockwave cannot see them so it warns you |
| `Critical paths with no discoverable test` | No test covers the web address that creates users. A mistake there could go unnoticed |
| `python -m pytest tests/test_users.py` | The test to run first. shockwave names it and never runs it |

One changed line and seven other files are in play. That is what I want to know before a change goes live and not after.

Every line in the full report also names its proof. That is the exact file and line. So you can check it yourself.

## Why I built it

Coding agents change code fast. They read a few files and edit them. They rarely see everything else that depends on the code they just touched. So a renamed function can break a part of the project the agent never opened.

I want to know what to test before something breaks. A good answer comes from the structure of the code. Guessing from file names is not enough.

I also believe a tool should keep what it saw apart from what it only suspects. shockwave marks every link as one or the other and tells you what it could not see.

## When to use it

* An AI agent changed your code and you want to know what else that affects
* You want to rename or delete something and need to know who uses it
* You review a change and want to know where to look first
* You have two ways to solve a problem and want to see which one reaches further
* You plan a change and want to know how big it really is

## When not to use it

* **To find bugs in the change itself.** shockwave shows what depends on your change. It cannot tell you if the change is right.
* **As proof that a change is safe.** It can miss links. An empty report is not a promise.
* **Instead of tests.** It tells you which tests matter. You still have to run them.
* **On projects in other languages.** It understands Python and JavaScript and TypeScript.
* **To write or repair code.** It only reports.

## Get started

You need one of the agents Claude Code or Codex or OpenCode and Python 3.10 or newer. Git is useful but not required.

To check your Python type `python --version` in a terminal. The terminal is the window where you type commands. On Windows open PowerShell. On a Mac open Terminal. If you have no Python yet you can get it for free at [python.org](https://www.python.org/downloads/).

**Claude Code.** Type these two lines in a terminal:

```
claude plugin marketplace add jaswanthkarjalaeshwar/shockwave
claude plugin install shockwave@shockwave-skills
```

If your terminal does not know the word `claude` then use the download below with `--agent claude-code`. That works for the desktop app too.

**Codex or OpenCode.** Click the green Code button at the top of this page and choose Download ZIP. Unpack the file and open a terminal in the folder where `README.md` is. Then type the line for your agent:

```
python tools/install_skill.py --agent codex --scope user --yes
python tools/install_skill.py --agent opencode --scope user --yes
```

On a Mac or on Linux type `python3` instead of `python`.

Now start a new session in your project and just ask in your own words:

* "What might this change break?"
* "Who uses the function create_user?"
* "What should I test after changing the users table?"
* "Which of these two plans affects less code?"

Your agent runs shockwave and explains the report to you. If it does not think of shockwave by itself then call it by name. In Claude Code type `/shockwave` and pick it from the list. In Codex type `$shockwave`. In OpenCode type `@shockwave`.

## Is it safe?

* It only reads. The only thing it writes is its own report.
* It never runs your code or your tests. It only suggests what to run.
* It works offline. There is no tracking and nothing is uploaded.
* It reads only the project folder you name. It skips files and folders where passwords and keys are kept.
* Code can contain comments that try to give an AI orders. shockwave points them out and does nothing with them.

One thing to know. When your agent runs shockwave it also reads the report. The report names files and functions of your project. So those go to your AI provider like everything else in that chat. If you do not want that then run shockwave yourself with the commands below.

## What it cannot do

* It cannot see who uses your code outside of the project folder.
* Some links are matched by name. They can be wrong and are marked as inferred.
* Code that decides only while it runs what to load next cannot be followed. The report lists such places.
* For JavaScript and TypeScript it reads the text of the code and does not check types. So it can miss things there.
* A linked test is no proof that the test checks the right thing.
* It does not notice when only the permissions of a file changed and you have not committed that yet.

## For technical readers

shockwave is also a normal command line tool. It is plain Python with no dependencies. Run it from a copy of this repository and put the path to your own project after `--repo`:

```
python3 -I skills/shockwave/scripts/shockwave.py analyze --repo ../my-project --worktree
python3 -I skills/shockwave/scripts/shockwave.py analyze --repo ../my-project --base main --merge-base --json-out report.json
python3 -I skills/shockwave/scripts/shockwave.py analyze --repo ../my-project --diff-file pr.diff
python3 -I skills/shockwave/scripts/shockwave.py analyze --repo ../my-project --symbol src/billing.py::charge --symbol-change signature
python3 -I skills/shockwave/scripts/shockwave.py dependents --repo ../my-project --target src/auth/session.ts::createSession
python3 -I skills/shockwave/scripts/shockwave.py symbols --repo ../my-project --query create_user
python3 -I skills/shockwave/scripts/shockwave.py compare-options --repo ../my-project --option A=plan-a.diff --option B=plan-b.diff
```

On Windows use `python` or `py -3`.

| Command | What it does |
|---|---|
| `analyze` | Full impact report for one change |
| `dependents` | Everything that depends on a file or a function |
| `symbols` | Finds where a name is defined so that you can point at it |
| `compare-options` | Puts alternative diffs side by side. A smaller diff is not automatically the safer one |
| `graph` | Exports the whole dependency map as JSON |
| `capabilities` | Shows what the tool can do on this machine |

<details>
<summary>What you can give it</summary>

* Uncommitted work including new files with `--worktree`
* Staged or unstaged changes with `--staged` and `--unstaged`
* A branch or a pull request with `--base main --merge-base`
* A saved diff with `--diff-file`. It checks for each file whether the diff is already applied
* Planned edits to files or functions with `--files` and `--symbol`
* A plan written in plain language with `--proposal-file`. It only matches names and paths and does not interpret the text

What it understands:

* Python through the standard library parser. That covers imports and calls and classes and the routes of Flask and FastAPI and Django
* JavaScript and TypeScript through a small tokenizer. That covers imports and exports and CommonJS and path aliases and workspaces and the routes of Express and Next.js
* JSON and TOML and INI keys and `.env` templates and SQL schema changes and Prisma models and Dockerfiles and GitHub workflows and package manifests

</details>

<details>
<summary>Options and output and exit codes</summary>

* `--critical "src/payments/**"` marks the paths that matter most
* `--exclude` skips paths and `--max-depth` limits how far it walks
* `--fail-on elevated` fails a CI step at that risk band
* `--deterministic` gives identical output on every run
* `--cache-dir` keeps an optional cache outside your repository
* `--format json` prints the full report. `--json-out` and `--md-out` write files and never overwrite one unless you add `--overwrite`

The JSON follows a versioned schema in `skills/shockwave/assets/schemas/report.schema.json`. Every field is explained in `skills/shockwave/references/output-contract.md`.

| Exit code | Meaning |
|---|---|
| 0 | A report was produced |
| 1 | A gate you asked for failed |
| 2 | Usage error |
| 3 | Refused for safety. The report says why |
| 4 | The input was unusable |

</details>

<details>
<summary>How it decides</summary>

* Direct means one step away over links seen in the code. Transitive means further away. Potential runtime means that at least one link was inferred.
* An import or a call it can resolve is a fact and is marked observed.
* A match by name is marked inferred. Think of an HTTP path or an SQL table or a config key.
* If two Python packages share a name you get a warning and not a guess.
* An edit to a comment has no impact. A change to one function does not flag files that only import a different one.
* Removed code is traced to everything that still refers to it.
* The risk band follows a published rubric in `skills/shockwave/references/risk-rubric.md`. It helps you sort work and is not a probability.
* Risky changes like database migrations and renamed settings get a suggested order of steps.

</details>

<details>
<summary>More about safety</summary>

* It refuses your home folder and never follows links out of the repository.
* It never reads `.env` files or key files or credential folders like `.ssh` and `.aws`.
* Git is used only to read stored history and file lists. It never touches your working files. So hooks and filter programs of a hostile repository cannot run.
* Secrets in quoted lines are masked before they reach a report. Masking is best effort.

The threat model is in `docs/security/threat-model.md`.

</details>

<details>
<summary>More ways to install it and how to remove it</summary>

shockwave is one folder: `skills/shockwave`. Every way to install it ends with a copy of that folder in one of these places:

| Agent | For one project | For all your projects |
|---|---|---|
| Claude Code | `.claude/skills/shockwave/` | `~/.claude/skills/shockwave/` |
| Codex | `.agents/skills/shockwave/` | `~/.agents/skills/shockwave/` |
| OpenCode | `.opencode/skills/shockwave/` | `~/.config/opencode/skills/shockwave/` |

OpenCode also reads the Claude Code and Codex folders. On Windows `~` is your user folder.

* Copy the folder by hand if you like.
* The installer takes `--scope project --project-dir <folder>` for a single project. Without `--yes` it only prints its plan. It never edits your agent settings.
* The skills CLI should work too: `npx skills add jaswanthkarjalaeshwar/shockwave --skill shockwave`. I have not tried that one yet.

To remove shockwave run `claude plugin uninstall shockwave@shockwave-skills` or delete the folder you copied.

Newer Codex versions see only the name of a skill and not what it does. So Codex may skip shockwave when you just ask a question. Type `$shockwave` or let Codex read the descriptions with this setting in `~/.codex/config.toml`:

```toml
[features]
omit_skill_descriptions = false
```

</details>

<details>
<summary>Where it was tested</summary>

* The full test suite runs on GitHub for every change. It covers Linux with Python 3.10 and 3.12 and 3.14 and it covers Windows and Mac with Python 3.13.
* OpenCode 2.2.7: a live run on 23 December 2026 passed. The agent picked the skill on its own.
* Codex CLI 0.180: every answer was right. With default settings Codex picked the skill on its own in only 1 of 3 runs. With the setting above it did so in 2 of 2.
* Claude Code 2.1.287: installing it as shown above works and Claude Code lists the skill. A full live run is still open.

Details are in `docs/evaluation/runtime-tests.md`. This is version 0.1.0 and an early release. An independent review found two critical and two high issues. All of them are fixed with tests and a second review confirmed the fixes. You can read it in `docs/review/`.

</details>

<details>
<summary>Working on the code</summary>

* Skill folder: `skills/shockwave` with `SKILL.md` and the entry script `scripts/shockwave.py`
* Tests: `python -m unittest discover -s tests -t .`
* Repository checks: `python tools/validate_skill.py` plus the other scripts in `tools/`
* Design notes: `docs/architecture/`

Issues and pull requests are welcome. Read `CONTRIBUTING.md` first.

</details>

## Words used here

| Word | What it means |
|---|---|
| Agent | An AI program that does work for you. It reads files and writes code and runs commands |
| Skill | A folder that teaches an agent something new. shockwave is one |
| Function | A named piece of code that does one job. Other code calls it by its name |
| Test | A small program that checks whether another piece of code does what it should |
| Repository | The folder that holds a project and its history |
| Route | A web address that a server answers |
| Pull request | A change that somebody proposes and that others look at before it goes in |

## Questions and bugs

Open an issue and tell me what happened. Please never attach private code or real secrets. Report security problems privately as described in `SECURITY.md`.

## License

MIT. You can use it and change it and share it for free. See `LICENSE`.
