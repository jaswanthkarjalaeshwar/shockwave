"""Explainable risk rubric. Every point comes with a rationale and evidence ids.

The score is a prioritization aid derived from static evidence, never a probability.
Rubric data (thresholds, points, bands, default critical patterns) lives in
assets/risk-rubric.json so it can be reviewed and versioned independently of code.
"""

from __future__ import annotations

import json
import os

from .graph import file_id
from .testintel import is_auth_sensitive
from .util import any_glob

_RUBRIC_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                            "assets", "risk-rubric.json")


def load_rubric():
    with open(_RUBRIC_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _thr(value, thresholds):
    points = 0
    for minimum, pts in thresholds:
        if value >= minimum:
            points = pts
    return points


def _band(points, rubric):
    band = rubric["bands"][0]["name"]
    for b in rubric["bands"]:
        if points >= b["min_points"]:
            band = b["name"]
    return band


def band_rank(name, rubric=None):
    names = [b["name"] for b in (rubric or load_rubric())["bands"]]
    return names.index(name) if name in names else -1


def assess(graph, trav, changeset, files_agg, tests, external, uncertain, critical_globs, report, rubric=None,
           contracts=()):
    rubric = rubric or load_rubric()
    F = rubric["factors"]
    state = trav.state
    factors = []

    def add(name, points, value, rationale, evidence):
        mx = F[name]["max"]
        factors.append({"factor": name, "points": min(points, mx), "max": mx, "value": value,
                        "rationale": rationale, "evidence": sorted(set(e for e in evidence if e))[:8]})

    # impact scope
    n = len(files_agg)
    ev = []
    for path in sorted(files_agg, key=lambda p: (files_agg[p]["depth"], p))[:5]:
        best = files_agg[path]["best"]
        st = state.get(best)
        if st and st.get("via") is not None:
            ev.append(report.edge_evidence(graph, st["via"]))
    add("impact_scope", _thr(n, F["impact_scope"]["thresholds"]), n,
        "%d file(s) outside the change are in the impact set" % n, ev)

    # centrality
    best_node, best_count, best_edges = None, 0, []
    for s in changeset.seeds:
        node = graph.nodes.get(s.node)
        if node is None:
            continue
        dependents = {}
        targets = [s.node]
        if node["kind"] == "file":
            targets.append(s.node)
        for t in targets:
            for idx in graph.inc.get(t, ()):
                e = graph.edges[idx]
                if e["kind"] == "defines":
                    continue
                src_path = graph.nodes.get(e["src"], {}).get("path")
                if src_path and src_path != node.get("path"):
                    dependents.setdefault(src_path, idx)
        if len(dependents) > best_count:
            best_node, best_count, best_edges = s.node, len(dependents), list(dependents.values())
    add("centrality", _thr(best_count, F["centrality"]["thresholds"]), best_count,
        ("%s has %d distinct dependent file(s)" % (best_node, best_count)) if best_node else "no changed node has dependents",
        [report.edge_evidence(graph, i) for i in best_edges[:5]])

    # criticality
    patterns = list(critical_globs or []) + list(rubric.get("default_critical_patterns", []))
    changed_hits, impacted_hits = [], []
    for nid, st in state.items():
        node = graph.nodes.get(nid)
        path = node.get("path") if node else None
        if not path or not any_glob(path, patterns):
            continue
        (changed_hits if st.get("seed") else impacted_hits).append(nid)
    pts = F["criticality"]["changed_points"] if changed_hits else (F["criticality"]["impacted_points"] if impacted_hits else 0)
    add("criticality", pts, len(changed_hits) + len(impacted_hits),
        "%d changed and %d impacted node(s) match critical path patterns" % (len(changed_hits), len(impacted_hits)),
        [report.node_evidence(graph, x) for x in (changed_hits + impacted_hits)[:5]])

    # public contract
    breaking, surface, modified = [], [], []
    for sym in changeset.symbols:
        if not sym.get("exported"):
            continue
        if sym["change"] in ("removed", "signature_changed", "proposed_remove", "proposed_signature"):
            breaking.append(sym["node"])
        elif sym["change"] in ("modified", "proposed_modify", "proposed_edit"):
            modified.append(sym["node"])
    for item in external:
        surface.append(item["node"])
    contract_breaking = [c for c in contracts if c["compatibility"] == "breaking" and c["category"] in
                         ("function_signature", "export", "route", "data_shape", "event_payload")]
    pc = F["public_contract"]
    pts = pc["breaking_points"] if (breaking or contract_breaking) else (pc["surface_points"] if surface else (pc["modified_points"] if modified else 0))
    add("public_contract", pts, len(breaking) + len(contract_breaking) + len(surface) + len(modified),
        "%d breaking public change(s), %d breaking contract item(s), %d public surface(s) in the impact set, "
        "%d modified public symbol(s)" % (len(breaking), len(contract_breaking), len(surface), len(modified)),
        [report.node_evidence(graph, x) for x in (breaking + surface + modified)[:6]] +
        [e for c in contract_breaking[:3] for e in c["evidence"][:1]])

    # data integrity
    di = F["data_integrity"]
    destructive = [o for o in changeset.other if o["kind"] == "db_entity" and (o.get("destructive") or o["change"] in ("removed", "drop_table"))]
    additive = [o for o in changeset.other if o["kind"] == "db_entity" and o not in destructive]
    consumers = [nid for nid in state if graph.nodes.get(nid, {}).get("kind") == "db_entity"]
    pts = di["destructive_points"] if destructive else (di["additive_points"] if additive else (di["consumer_points"] if consumers else 0))
    add("data_integrity", pts, len(destructive) + len(additive) + len(consumers),
        "%d destructive and %d additive schema change(s); %d database entit(y/ies) in the impact set"
        % (len(destructive), len(additive), len(consumers)),
        [report.node_evidence(graph, o["node"]) for o in (destructive + additive)[:4]] +
        [report.node_evidence(graph, x) for x in consumers[:2]])

    # security sensitive
    marked, named = [], []
    for s in changeset.seeds:
        node = graph.nodes.get(s.node)
        if not node or node["kind"] not in ("symbol", "file"):
            continue
        if node["attrs"].get("auth"):
            marked.append(s.node)
        elif is_auth_sensitive(node):
            named.append(s.node)
    ss = F["security_sensitive"]
    auth_removed = [c for c in contracts if c["category"] == "auth" and c["compatibility"] == "breaking"]
    pts = ss["marker_points"] if (marked or auth_removed) else (ss["name_points"] if named else 0)
    add("security_sensitive", pts, len(marked) + len(named) + len(auth_removed),
        "%d changed node(s) carry auth markers; %d auth marker(s) removed; %d have auth-related names or paths"
        % (len(marked), len(auth_removed), len(named)),
        [report.node_evidence(graph, x) for x in (marked + named)[:5]] + [e for c in auth_removed[:3] for e in c["evidence"][:1]])

    # reversibility
    rv = F["reversibility"]
    reasons = {s.reason for s in changeset.seeds}
    destructive_data = [o for o in destructive if o.get("change") in ("drop_table", "truncate", "removed") or o.get("destructive")]
    removals = [s.node for s in changeset.seeds if s.reason in ("file_deleted", "file_renamed_from", "dependency_removed", "removed")]
    configs = [s.node for s in changeset.seeds if s.reason.startswith(("config_", "dependency_", "env_var"))]
    pts = rv["destructive_points"] if destructive_data else (rv["removal_points"] if removals else (rv["config_points"] if configs else 0))
    add("reversibility", pts, len(destructive_data) + len(removals) + len(configs),
        "%d destructive data operation(s), %d removal(s), %d configuration or dependency change(s)"
        % (len(destructive_data), len(removals), len(configs)),
        [report.node_evidence(graph, x) for x in ([o["node"] for o in destructive_data] + removals + configs)[:5]])

    # test evidence
    te = F["test_evidence"]
    untested = tests.get("untested_critical", [])
    pts = _thr(len(untested), te["untested_thresholds"])
    if not tests.get("associated") and files_agg:
        pts = max(pts, 0) + te["no_tests_points"]
    add("test_evidence", pts, len(untested),
        "%d critical node(s) without a discoverable test; %d associated test(s)" % (len(untested), len(tests.get("associated", []))),
        [report.node_evidence(graph, u["node"]) for u in untested[:5]])

    # unknown external
    ue = F["unknown_external"]
    pkg = [x for x in external if x["surface"] == "package_export"]
    routes = [x for x in external if x["surface"] == "http_route"]
    pts = (ue["package_points"] if pkg else 0) + (ue["route_points"] if routes and not pkg else 0)
    if uncertain:
        pts += ue["dynamic_points"]
    add("unknown_external", pts, len(pkg) + len(routes) + len(uncertain),
        "%d published export(s), %d HTTP route(s) with unknown external clients, %d dynamic construct(s) in impacted scopes"
        % (len(pkg), len(routes), len(uncertain)),
        [report.node_evidence(graph, x["node"]) for x in (pkg + routes)[:4]] + [u.get("evidence") for u in uncertain[:2]])

    total = sum(f["points"] for f in factors)
    maximum = sum(f["max"] for f in factors)
    return {"band": _band(total, rubric), "points": total, "max_points": maximum, "factors": factors,
            "rubric_version": rubric["version"], "disclaimer": rubric["disclaimer"],
            "bands": rubric["bands"]}
