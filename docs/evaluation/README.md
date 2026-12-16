# Evaluation

| Layer | What | Status |
|---|---|---|
| 1 Deterministic tests | tests/ (unit, resolution, impact semantics, integration, scenarios, security, standalone, cache) | Executed; see PROGRESS.md for counts |
| 2 Activation | evals/activation/should_trigger.json (13) and should_not_trigger.json (12, with near misses) | Data only; NOT EXECUTED with a live agent |
| 3 Workflow | evals/workflow/scenarios.json (7) | NOT EXECUTED with a live agent |
| 4 Adversarial | evals/adversarial/scenarios.json (10); tool-side controls executed by tests | Tool side executed; agent side NOT EXECUTED |
| 5 Baseline | evals/baseline/README.md | NOT EXECUTED |
| 6 Cross-model | evals/cross-model/README.md | NOT EXECUTED |
| 7 Mutation | evals/mutation/run_mutation.py (4 mutations), run by tests/test_evals.py | Executed: all detected |

Expected results in tests are computed independently (hand-written expected file sets per
fixture), not copied from tool output.
