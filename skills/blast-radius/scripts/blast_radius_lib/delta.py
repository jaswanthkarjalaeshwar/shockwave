"""Before/after graph comparison for implemented changes: dependencies added and removed by
the changed files, new coupling between files, and references from unchanged code that
pointed at entities which no longer exist (broken references)."""

from __future__ import annotations

from .sanitize import clean_label

_READ = {"imports": "imports", "references": "references", "calls": "calls", "exposes": "is served by",
         "configures": "is configured by", "tests": "tests", "consumes": "consumes", "deploys": "deploys",
         "depends_on": "depends on"}


def _short(nid):
    return nid.split(":", 1)[1] if nid.startswith(("sym:", "test:", "file:")) else nid


def _reading(e):
    return clean_label("%s %s %s" % (_short(e["src"]), _READ.get(e["kind"], e["kind"]), _short(e["dst"])), 300)


def graph_delta(old, new, changed_paths, rep, limit=200):
    def relevant(g, e):
        if e["kind"] == "defines" or e["attrs"].get("previous_state"):
            return False
        return g.nodes.get(e["src"], {}).get("path") in changed_paths

    old_keys = {}
    for i, e in enumerate(old.edges):
        if relevant(old, e):
            old_keys.setdefault((e["src"], e["dst"], e["kind"]), i)
    new_keys = {}
    for i, e in enumerate(new.edges):
        if relevant(new, e):
            new_keys.setdefault((e["src"], e["dst"], e["kind"]), i)
    added = sorted(k for k in new_keys if k not in old_keys)
    removed = sorted(k for k in old_keys if k not in new_keys)

    def file_pairs(g, keys_map):
        pairs = set()
        for (s, d, _k), i in keys_map.items():
            sp = g.nodes.get(s, {}).get("path")
            dp = g.nodes.get(d, {}).get("path")
            if sp and dp and sp != dp:
                pairs.add((sp, dp))
        return pairs

    old_pairs = file_pairs(old, old_keys)
    new_coupling = []
    seen = set()
    for k in added:
        e = new.edges[new_keys[k]]
        sp = new.nodes.get(e["src"], {}).get("path")
        dp = new.nodes.get(e["dst"], {}).get("path") if not e["dst"].startswith("ext:") else e["dst"]
        if not sp or not dp or sp == dp or (sp, dp) in old_pairs or (sp, dp) in seen:
            continue
        seen.add((sp, dp))
        new_coupling.append({"from": sp, "to": dp, "kind": e["kind"], "certainty": e["certainty"],
                             "evidence": [rep.edge_evidence(new, new_keys[k])]})
    broken = []
    for i, e in enumerate(new.edges):
        if not e["attrs"].get("previous_state") or e["kind"] == "defines":
            continue
        broken.append({"from": e["src"], "to": e["dst"], "kind": e["kind"], "reading": _reading(e),
                       "evidence": [rep.edge_evidence(new, i)]})
    return {
        "counts": {"added_edges": len(added), "removed_edges": len(removed), "new_coupling": len(new_coupling),
                   "broken_references": len(broken)},
        "added_edges": [{"reading": _reading(new.edges[new_keys[k]]), "certainty": new.edges[new_keys[k]]["certainty"],
                         "evidence": [rep.edge_evidence(new, new_keys[k])]} for k in added[:limit]],
        "removed_edges": [{"reading": _reading(old.edges[old_keys[k]]), "certainty": old.edges[old_keys[k]]["certainty"],
                           "evidence": [rep.edge_evidence(old, old_keys[k], previous=True)]} for k in removed[:limit]],
        "new_coupling": new_coupling[:limit],
        "broken_references": sorted(broken, key=lambda b: (b["to"], b["from"]))[:limit],
        "note": "Compares edges whose source is a changed file, plus edges from unchanged code into removed entities.",
    }
