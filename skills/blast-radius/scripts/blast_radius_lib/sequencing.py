"""Advisory change sequencing. Rules fire only when the report contains supporting evidence;
nothing here is ever executed. Orders are derived from the graph (providers before consumers,
cycles reported as groups)."""

from __future__ import annotations

from collections import defaultdict

from .sanitize import clean_label


def _sccs(nodes, deps):
    """Tarjan's strongly connected components (iterative)."""
    index, low, on, stack, out = {}, {}, set(), [], []
    counter = [0]
    for root in nodes:
        if root in index:
            continue
        work = [(root, iter(sorted(deps[root])))]
        index[root] = low[root] = counter[0]
        counter[0] += 1
        stack.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter[0]
                    counter[0] += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(sorted(deps[w]))))
                    advanced = True
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                out.append(sorted(comp))
    return out


def file_order(graph, paths):
    """Order files providers first. Returns (order, cycles) where cycles are real dependency cycles (SCCs > 1)."""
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
    comps = _sccs(paths, deps)
    comp_of = {p: i for i, c in enumerate(comps) for p in c}
    cdeps = defaultdict(set)
    for p in paths:
        for d in deps[p]:
            if comp_of[p] != comp_of[d]:
                cdeps[comp_of[p]].add(comp_of[d])
    users = defaultdict(set)
    for c, ds in cdeps.items():
        for d in ds:
            users[d].add(c)
    indeg = {i: len(cdeps[i]) for i in range(len(comps))}
    ready = sorted((i for i in indeg if indeg[i] == 0), key=lambda i: comps[i][0])
    order = []
    while ready:
        i = ready.pop(0)
        order.extend(comps[i])
        for u in users[i]:
            indeg[u] -= 1
            if indeg[u] == 0:
                ready.append(u)
        ready.sort(key=lambda i: comps[i][0])
    cycles = [c for c in comps if len(c) > 1]
    return order, cycles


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
        for cyc in cycles[:3]:
            steps.append("These callers form a dependency cycle and must change together: " + ", ".join(cyc[:10]))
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
            for cyc in cycles[:3]:
                steps.append("Cycle among changed files (land together): " + ", ".join(cyc[:10]))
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
