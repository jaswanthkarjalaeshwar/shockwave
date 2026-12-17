# Contributing

## Ground rules

- Runtime code in `skills/blast-radius/scripts/` uses the Python standard library only and must
  parse with the Python 3.10 grammar (`tools/check_stdlib_only.py`).
- No code path may execute analysed content, use the network, or write outside explicit output
  paths (`tools/security_lint.py`). New git invocations go through `gitio.Git.run`.
- Fixtures are synthetic. Build secret-like strings at runtime; never commit real credentials
  or proprietary code (`tools/scan_secrets.py`).
- Tests, fixtures and evaluations stay outside `skills/blast-radius/` so the installed skill
  carries no hostile sample content.
- Never change a test only to make it pass; fix the cause or document the limitation.

## Workflow

```
python -m unittest discover -s tests -t . -v      # run on Python 3.10+ (CI: 3.10, 3.12, 3.13, 3.14)
python tools/validate_skill.py
python tools/security_lint.py
python tools/check_stdlib_only.py
python tools/scan_secrets.py
python tools/package_skill.py                     # deterministic zip; run twice, hashes must match
```

## Adding a language adapter

1. Add `adapters/<lang>.py` with `ADAPTER_VERSION` and `extract(rel, text) -> facts` (same fact
   keys as the Python and JS adapters: `symbols`, `imports`, `scopes`, `env`, `routes`, ...).
2. Register extensions in `adapters/__init__.py`.
3. Add resolution to `linker.py` and tests in `tests/` with independently computed expectations.
4. Document what is supported and what is heuristic in `references/language-support.md`.

Bump `ADAPTER_VERSION` whenever extracted facts change; the cache keys on it.

## Commit messages

Imperative mood, one topic per commit.

## License

By contributing you agree that your contributions are licensed under the MIT license in `LICENSE`.
