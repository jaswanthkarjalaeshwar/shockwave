"""compare-options: analyse alternative implementations (each a unified diff) against the same
repository and compare observed dependencies, impact, contract changes, uncertainty and risk.
A smaller diff is never treated as lower risk by itself."""

from __future__ import annotations

import copy
import re

from .commands import Result, capabilities_dict, run_analyze
from .report import Report
from .util import UsageError, stable_id

CAVEAT = ("This comparison is structural. A smaller diff or a lower risk band does not mean lower business risk; it "
          "does not account for correctness, product intent, data migration effort or consumers outside this "
          "repository. Options analysed with different coverage (see status) are not directly comparable.")


def _parse_options(values):
    out = []
    for raw in values or []:
        if "=" not in raw:
            raise UsageError("--option expects NAME=DIFF_FILE, got %r" % raw)
        name, path = raw.split("=", 1)
        name = name.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,40}", name):
            raise UsageError("option names may use letters, digits, '.', '_' and '-' (max 40): %r" % name)
        if any(n == name for n, _ in out):
            raise UsageError("duplicate option name %r" % name)
        out.append((name, path))
    if len(out) < 2:
        raise UsageError("compare-options needs at least two --option NAME=DIFF_FILE values")
    return out


def run_compare(args):
    options = _parse_options(args.option)
    if not args.repo:
        raise UsageError("--repo is required for compare-options")
    rep = Report("compare-options", args.deterministic)
    rows = []
    sub_reports = []
    for name, path in options:
        sub = copy.copy(args)
        for attr in ("staged", "unstaged", "worktree", "merge_base"):
            setattr(sub, attr, False)
        for attr in ("base", "head", "files", "symbol", "proposal_file"):
            setattr(sub, attr, None)
        sub.diff_file = path
        sub.fail_on = None
        sub.change_status = getattr(args, "change_status", None) or "proposed"
        result = run_analyze(sub, command="compare-options:" + name)
        r = result.report
        sub_reports.append((name, r))
        counts = (r.get("impact") or {}).get("counts") or {}
        contracts = r.get("contracts") or []
        lines = sum((f.get("added_lines") or 0) + (f.get("deleted_lines") or 0) for f in (r.get("changes") or {}).get("files", []))
        direct_nodes = sum(1 for n in (r.get("impact") or {}).get("nodes", []) if n["class"] in ("direct", "transitive"))
        rows.append({
            "name": name, "status": r["status"]["state"], "status_reasons": r["status"]["reasons"],
            "change_status": (r.get("scope", {}).get("change") or {}).get("status") or "unknown",
            "changed_files": len((r.get("changes") or {}).get("files", [])),
            "changed_symbols": len((r.get("changes") or {}).get("symbols", [])),
            "diff_lines": lines,
            "direct": counts.get("direct", 0), "transitive": counts.get("transitive", 0),
            "potential_runtime": counts.get("potential_runtime", 0),
            "observed_dependent_nodes": direct_nodes,
            "external_surfaces": len((r.get("impact") or {}).get("external_consumer", [])),
            "contract_changes": sum(1 for c in contracts if c["compatibility"] in ("breaking", "potentially_breaking")),
            "breaking_contracts": sum(1 for c in contracts if c["compatibility"] == "breaking"),
            "uncertainties": len(r.get("uncertainties") or []),
            "inferred_edges_on_paths": (r.get("summary") or {}).get("inferred_edges_on_paths", 0),
            "risk_band": (r.get("risk") or {}).get("band", "unknown"),
            "risk_points": (r.get("risk") or {}).get("points", 0),
            "untested_critical": len(((r.get("tests") or {}).get("untested_critical")) or []),
        })
        for e in r.get("evidence", []):
            rep.evidence.setdefault(e["id"], e)
        for s in r.get("security_events", []):
            rep.security_event(s["kind"], "[%s] %s" % (name, s["detail"]), s["action"], s.get("evidence"))
        if r["status"]["state"] != "complete":
            rep.partial("option %s: %s" % (name, "; ".join(r["status"]["reasons"]) or r["status"]["state"]))
    analysed = [row for row in rows if row["status"] in ("complete", "partial")]
    observations = []
    if analysed:
        def pick(key, best=min):
            value = best(row[key] for row in analysed)
            return [row["name"] for row in analysed if row[key] == value], value
        names, v = pick("observed_dependent_nodes")
        observations.append("Fewest observed dependents (direct and transitive nodes): %s (%d)." % (", ".join(names), v))
        totals = {row["name"]: row["direct"] + row["transitive"] + row["potential_runtime"] for row in analysed}
        low = min(totals.values())
        observations.append("Smallest impacted file set: %s (%d files)." % (", ".join(n for n, t in totals.items() if t == low), low))
        unc = {row["name"]: row["uncertainties"] + row["potential_runtime"] + row["inferred_edges_on_paths"] for row in analysed}
        high = max(unc.values())
        observations.append("Greatest uncertainty (uncertain constructs, runtime-only files, inferred links): %s (%d)."
                            % (", ".join(n for n, u in unc.items() if u == high), high))
        names, v = pick("breaking_contracts")
        observations.append("Fewest breaking contract changes: %s (%d)." % (", ".join(names), v))
        smallest_diff = min(analysed, key=lambda row: (row["diff_lines"], row["name"]))
        riskiest = max(analysed, key=lambda row: (row["risk_points"], row["name"]))
        if smallest_diff["name"] == riskiest["name"] and len(analysed) > 1 and riskiest["risk_points"] > min(
                row["risk_points"] for row in analysed):
            observations.append("Option %s has the smallest diff (%d lines) but the highest risk points (%d): a smaller "
                                "diff is not lower risk here." % (smallest_diff["name"], smallest_diff["diff_lines"],
                                                                   riskiest["risk_points"]))
    if len({row["status"] for row in rows}) > 1:
        observations.append("Options were analysed with different coverage; compare them with care.")
    for name, r in sub_reports:
        top = [f for f in (r.get("risk") or {}).get("factors", []) if f["points"]]
        ev = [e for f in top[:2] for e in f["evidence"][:2]]
        row = next(x for x in rows if x["name"] == name)
        rep.finding("option_summary", "Option %s: %d direct, %d transitive, %d runtime file(s); %d breaking contract(s); "
                    "risk %s" % (name, row["direct"], row["transitive"], row["potential_runtime"], row["breaking_contracts"],
                                 row["risk_band"]), "info", "derived", "comparison", "medium",
                    "each option analysed independently with the same options and budgets", ev, {"option": name})
    caps = capabilities_dict(None)
    caps_mode = sub_reports[0][1]["execution"]["mode"] if sub_reports else "standard"
    if all(r["status"]["state"] == "blocked" for _n, r in sub_reports):
        rep.blocked("no option could be analysed")
    summary = {"headline": "compared %d options; see comparison.observations" % len(rows), "options": len(rows)}
    scope = {"command": "compare-options", "repository": (sub_reports[0][1].get("scope") or {}).get("repository"),
             "options": [{"name": n, "diff_file_sha256": next((i["sha256"] for i in r.get("inputs", []) if i["kind"] == "diff_file"), None)}
                         for n, r in sub_reports]}
    rep.inputs = [i for _n, r in sub_reports for i in r.get("inputs", [])]
    sections = {"comparison": {"options": rows, "observations": observations, "caveat": CAVEAT}}
    env = rep.envelope(caps_mode, caps["capabilities"], scope, summary, sections,
                       {"analyzed": {"options": len(rows)}, "skipped": [], "unsupported": [],
                        "notes": ["each option is a full analyze --diff-file run; per-option details are summarised"]},
                       {"files_read": sum((r.get("resources") or {}).get("files_read", 0) for _n, r in sub_reports),
                        "bytes_read": sum((r.get("resources") or {}).get("bytes_read", 0) for _n, r in sub_reports)},
                       ("compare", [stable_id("O", n, r["run"]["id"]) for n, r in sub_reports]))
    code = 3 if env["status"]["state"] == "blocked" else 0
    return Result(env, code)
