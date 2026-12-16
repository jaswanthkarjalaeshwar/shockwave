# Baseline comparison (NOT EXECUTED)

Planned comparison on fixtures/polyglot and the scenario repositories in tests/:

- A: agent without the skill, B: agent with SKILL.md text only (no scripts), C: full skill.
- Measures: correct direct/transitive files (precision and recall against the expected sets in
  tests/test_integration.py), unsupported claims, evidence quality, tokens, wall time.

Status: not run. No results are claimed. Running it needs live agent sessions with recorded
transcripts; do not report improvements until it has been executed.
