# Risk rubric (version 1.0.0)

The risk band is a prioritization aid computed from static evidence. It is not a calibrated
probability of failure. Thresholds and points live in `assets/risk-rubric.json`; every factor
in a report carries a rationale and evidence ids.

| Factor | Max | Points |
|---|---|---|
| impact_scope | 4 | files in the impact set: 1+ = 1, 4+ = 2, 11+ = 3, 31+ = 4 |
| centrality | 3 | most distinct dependent files of one changed node: 3+ = 1, 10+ = 2, 25+ = 3 |
| criticality | 3 | changed node (3) or impacted node (2) in `--critical` globs or default critical patterns (auth, security, payments, billing, checkout, migrations, crypto, permissions) |
| public_contract | 3 | removed or signature-changed public symbol (3); public surface (package export, HTTP route) in the impact set (2); modified public symbol (1) |
| data_integrity | 4 | destructive schema change: drop/rename/alter column, drop/truncate table (4); additive schema change (2); database entity reached by impact only (1) |
| security_sensitive | 3 | changed code with auth decorators or dependencies (3); auth-related names or paths (2) |
| reversibility | 3 | destructive data operation (3); deleted/renamed files or removed dependencies (2); config, env or dependency changes (1) |
| test_evidence | 3 | critical nodes with no discoverable test: 1+ = 2, 5+ = 3; plus 1 when nothing in a non-empty impact set has a linked test |
| unknown_external | 3 | published package export in the impact set (2) or HTTP route only (1); plus 1 for dynamic imports, reflection or DI in impacted scopes |

Bands by total points: low 0 to 3, moderate 4 to 7, elevated 8 to 12, high 13 or more.

## How to use it

- Sort follow-up work by the factors with points, not by the total alone.
- A low band with `partial` status or many uncertainties is weak evidence of low risk.
- A smaller diff is not necessarily lower risk: centrality, contracts and data changes dominate.
- `--fail-on elevated` makes CI fail at or above a band; agree the threshold with the team.

## What the rubric does not know

Business importance, production traffic, feature flags already in place, test quality,
deployment topology and consumers outside the repository. State these gaps when reporting.
