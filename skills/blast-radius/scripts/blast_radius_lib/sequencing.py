"""Advisory change sequencing. Rules fire only when the report contains supporting evidence;
nothing here is ever executed. Orders are derived from the graph (providers before consumers,
cycles reported as groups)."""

from __future__ import annotations

from collections import defaultdict

from .sanitize import clean_label


def file_order(graph, paths):
    """Topological order of files, dependencies (providers) first. Returns (order, cycles)."""
    paths = sorted(set(p for p in paths if p))
    pset = set(paths)
    deps = defaultdict(set)
    for e in graph.edges:
        if e["kind"] == "defines":
            continue
        sp = graph.nodes.get(e["src"], {}).get("path")
        dp = graph.nodes.get(e["dst"], {}).get("path")
        if sp in pset and dp in pset and sp != dp:
            deps[sp].add(dp)
    indeg = {p: len(deps[p]) for p in paths}
    users = defaultdict(set)
    for p, ds in deps.items():
        for d in ds:
            users[d].add(p)
    ready = sorted(p for p in paths if indeg[p] == 0)
    order = []
    while ready:
        p = ready.pop(0)
        order.append(p)
        for u in sorted(users[p]):
            indeg[u] -= 1
            if indeg[u] == 0:
                ready.append(u)
        ready.sort()
    rest = [p for p in paths if p not in order]
    cycles = [rest] if rest else []
    return order + rest, cycles


def plan(graph, cs, contracts, files_agg, external, state):
    items = []

    def add(strategy, text, steps, basis, evidence):
        items.append({"strategy": strategy, "text": text, "steps": [clean_label(s, 300) for s in steps],
                      "basis": basis, "evidence": sorted(set(e for e in evidence if e))[:8], "advisory": True})

    breaking = [c for c in contracts if c["compatibility"] == "breaking" and c["category"] in
                ("function_signature", "export", "route", "data_shape", "event_payload")]
    if breaking:
        callers = sorted(p for p, a in files_agg.items() if a["class"] in ("direct", "transitive") and not a.get("test"))
        order, cycles = file_order(graph, callers)
        steps = ["Add the new form next to the old one (optional parameter, overload, wrapper, or keep the old export "
                 "as an alias) so existing callers keep working.",
                 "Migrate callers, providers before consumers: " + (", ".join(order[:15]) or "no callers found in this repository")
                 + (" ..." if len(order) > 15 else ""),
                 "Remove the old form in a later change, after callers (and any external consumers) have moved."]
        if cycles:
            steps.append("These callers form a dependency cycle and must change together: " + ", ".join(cycles[0][:10]))
        if any(x["surface"] == "package_export" for x in external):
            steps.append("Published package exports are affected: follow a deprecation period and a major version bump.")
        add("compatibility_first", "Introduce breaking interface changes compatibility-first.", steps,
            "%d breaking contract change(s)" % len(breaking), [e for c in breaking for e in c["evidence"][:1]])
    schema = [c for c in contracts if c["category"] == "db_schema" and c["compatibility"] in ("breaking", "potentially_breaking")]
    if schema:
        add("expand_contract", "Apply the schema change as expand, migrate, contract.",
            ["Expand: add new columns or tables as nullable or with defaults; do not drop or rename yet.",
             "Deploy code that writes both the old and new shape and reads the new one with a fallback.",
             "Backfill existing rows; verify counts and constraints.",
             "Switch reads fully to the new shape; monitor.",
             "Contract: drop or rename the old columns or tables in a later release, after a backup."],
            "%d breaking or potentially breaking schema change(s)" % len(schema), [e for c in schema for e in c["evidence"][:1]])
    renamed_cfg = [c for c in contracts if c["category"] in ("config_key", "env_var") and c["compatibility"] in
                   ("breaking", "potentially_breaking")]
    if renamed_cfg:
        add("dual_read", "Read both the old and the new configuration name for one release.",
            ["Read the new key or variable first and fall back to the old one; log when the fallback is used.",
             "Update every environment and configuration file (see the env and config entries in the impact set).",
             "Remove the fallback once no environment uses the old name."],
            "%d removed or changed configuration key(s) or environment variable(s)" % len(renamed_cfg),
            [e for c in renamed_cfg for e in c["evidence"][:1]])
    runtime = [p for p, a in files_agg.items() if a["class"] == "potential_runtime"]
    if len(runtime) >= 3 or any(x["surface"] == "http_route" for x in external):
        add("feature_flag", "Consider shipping the behaviour change behind a feature flag.",
            ["Guard the new behaviour with a flag that defaults to the old behaviour.",
             "Enable it for a small share of traffic or one environment and watch the runtime-coupled consumers: "
             + (", ".join(sorted(runtime)[:10]) or "external HTTP clients"),
             "Remove the flag and the old path after the rollout."],
            "%d potential runtime file(s) and %d external surface(s)" % (len(runtime), len(external)), [])
    changed = sorted(f["path"] for f in cs.files if f.get("path") and f.get("status") not in ("deleted",))
    if len(changed) > 1:
        order, cycles = file_order(graph, changed)
        if len(order) > 1:
            steps = ["Review and land changes in this order (providers first): " + ", ".join(order[:20])]
            if cycles:
                steps.append("Cycle among changed files (land together): " + ", ".join(cycles[0][:10]))
            add("provider_first", "Order the changed files so dependencies land before their users.", steps,
                "%d changed files with dependencies between them" % len(changed), [])
    rollback = []
    reasons = {s.reason for s in cs.seeds}
    if any(c["category"] == "db_schema" and c["compatibility"] == "breaking" for c in contracts):
        rollback.append("Destructive schema changes cannot be rolled back by reverting code: take a backup or keep the "
                        "old columns until the release is proven.")
    if {"file_deleted", "file_renamed_from"} & reasons:
        rollback.append("Reverting restores deleted or renamed files; regenerate any build artifacts that cached the old paths.")
    if any(r.startswith("dependency_") for r in reasons):
        rollback.append("Revert the lockfile together with the manifest so the previous versions are restored exactly.")
    if any(r.startswith(("config_", "env_var")) for r in reasons):
        rollback.append("Keep the previous configuration values available until the release is confirmed.")
    if rollback:
        add("rollback", "Rollback considerations.", rollback, "change types in this report", [])
    return items
