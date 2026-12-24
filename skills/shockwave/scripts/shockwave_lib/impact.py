"""Reverse impact traversal.

Pass 1 follows only observed static edges (imports, references, calls, tests, exposes,
deploys): nodes reached at depth 1 are *direct*, deeper ones *transitive*. Pass 2
continues from everything reached with inferred and runtime-coupling edges (dynamic
imports, env/config, DB, HTTP consumers, naming conventions): nodes first reached there
are *potential runtime* impact. Traversal is breadth-first, cycle-safe (each node is
re-processed only when its impact mode becomes stronger), depth-bounded, and keeps the
shortest path to every node as evidence.

Modes: ``import`` (only the import statement is affected; does not propagate), ``symbol``
(behaviour may change), ``whole`` (module-level side effects; every importer affected),
``broken`` (removed or renamed; importers and callers fail).
"""

from __future__ import annotations

import posixpath
from collections import deque

from .graph import file_id, sym_id

STRENGTH = {"import": 0, "added": 1, "symbol": 1, "whole": 2, "broken": 3}
RUNTIME_KINDS = {"consumes", "configures"}


def merge_ghosts(new_graph, old_graph, changed_paths):
    """Add entities that exist only in the old state, with incoming edges from unchanged sources."""
    added = 0
    for nid in sorted(old_graph.nodes):
        if nid in new_graph.nodes:
            continue
        node = old_graph.nodes[nid]
        attrs = dict(node["attrs"])
        attrs["ghost"] = True
        new_graph.add_node(nid, node["kind"], node["name"], node["path"], node["line"], node["end"], **attrs)
        added += 1
    if not added:
        return 0
    for e in old_graph.edges:
        dst_node = new_graph.nodes.get(e["dst"])
        if dst_node is None or not dst_node["attrs"].get("ghost"):
            continue
        src = e["src"]
        if src not in new_graph.nodes:
            continue
        if e["kind"] != "defines":
            src_path = old_graph.nodes.get(src, {}).get("path")
            if src_path in changed_paths or new_graph.nodes[src]["attrs"].get("ghost"):
                continue
        prov = e["provenance"]
        attrs = dict(e["attrs"])
        attrs["previous_state"] = True
        new_graph.add_edge(src, e["dst"], e["kind"], e["certainty"], prov["adapter"], prov["rule"], prov["path"],
                           prov["line"], **attrs)
    return added


class Traversal:
    def __init__(self, graph, export_names, max_depth=25, max_nodes=250000):
        self.g = graph
        self.export_names = export_names
        self.max_depth = max_depth
        self.max_nodes = max_nodes
        self.state = {}
        self.depth_limited = False
        self.node_limited = False

    def _neighbors(self, v, m):
        g = self.g
        node = g.nodes.get(v)
        if node is None or m == "import":
            return
        kind = node["kind"]
        if kind in ("symbol", "test"):
            parent = node["attrs"].get("parent")
            if parent:
                cls = sym_id(node["path"], parent)
                if cls in g.nodes:
                    yield cls, None, ("broken" if m == "broken" else "symbol"), False, True
            elif node.get("path"):
                names = self.export_names(node["path"], node["name"])
                if names:
                    for idx in g.inc.get(file_id(node["path"]), ()):
                        e = g.edges[idx]
                        if e["kind"] != "imports":
                            continue
                        enames = set(e["attrs"].get("names") or ())
                        rule = e["provenance"]["rule"]
                        star = "*" in enames and rule in ("es_reexport_star", "star_import")
                        dynamic = "*" in enames and rule in ("importlib_literal", "dynamic_import")
                        if dynamic:
                            yield e["src"], idx, ("broken" if m == "broken" else "symbol"), True, False
                        elif enames & names or star:
                            yield e["src"], idx, ("broken" if m == "broken" else "import"), e["certainty"] == "inferred", False
        for idx in g.inc.get(v, ()):
            e = g.edges[idx]
            k = e["kind"]
            u = e["src"]
            inferred = e["certainty"] == "inferred"
            if k == "defines":
                continue
            if k == "imports":
                if kind == "file":
                    if m in ("whole", "broken"):
                        yield u, idx, m, inferred, False
                    elif m == "added":
                        yield u, idx, "import", inferred, False
                elif kind in ("external_package", "module"):
                    yield u, idx, ("broken" if m == "broken" else "import"), inferred, False
                continue
            if k == "depends_on":
                ukind = g.nodes.get(u, {}).get("kind")
                if ukind in ("artifact", "module"):
                    yield u, idx, ("broken" if m == "broken" else "symbol"), inferred, False
                continue
            if k in ("references", "calls", "tests"):
                ukind = g.nodes.get(u, {}).get("kind")
                if ukind == "file" and k != "tests":
                    new = "broken" if m == "broken" else "whole"
                else:
                    new = "broken" if m == "broken" else "symbol"
                yield u, idx, new, inferred, False
            elif k in ("exposes", "consumes", "configures", "deploys"):
                yield u, idx, ("broken" if m == "broken" else "symbol"), inferred or k in RUNTIME_KINDS, False

    def direct_dependents(self, nid, mode="symbol"):
        """(dependent node, edge index) pairs one hop from nid, using the traversal's own rules."""
        out = []
        for u, idx, _m, _runtime, containment in self._neighbors(nid, mode):
            if not containment and idx is not None:
                out.append((u, idx))
        return out

    def _visit(self, u, depth, mode, phase, via, prev, containment, queue):
        cur = self.state.get(u)
        if cur is not None:
            if STRENGTH[mode] <= STRENGTH[cur["mode"]]:
                return
            cur["mode"] = mode
            if depth < cur["depth"]:
                cur.update(depth=depth, via=via, prev=prev, containment=containment)
            queue.append(u)
            return
        if len(self.state) >= self.max_nodes:
            self.node_limited = True
            return
        self.state[u] = {"depth": depth, "mode": mode, "phase": phase, "via": via, "prev": prev,
                         "containment": containment, "seed": False}
        queue.append(u)

    def run(self, seeds):
        queue = deque()
        for s in seeds:
            if s.node not in self.g.nodes:
                continue
            cur = self.state.get(s.node)
            if cur is None:
                self.state[s.node] = {"depth": 0, "mode": s.mode, "phase": 1, "via": None, "prev": None,
                                      "containment": False, "seed": True, "reason": s.reason}
                queue.append(s.node)
            elif STRENGTH[s.mode] > STRENGTH[cur["mode"]]:
                cur["mode"] = s.mode
        for phase in (1, 2):
            if phase == 2:
                queue = deque(sorted(self.state, key=lambda n: (self.state[n]["depth"], n)))
            while queue:
                v = queue.popleft()
                st = self.state[v]
                d = st["depth"]
                for u, idx, new_mode, runtime, containment in self._neighbors(v, st["mode"]):
                    if phase == 1 and runtime:
                        continue
                    nd = d if containment else d + 1
                    if nd > self.max_depth:
                        self.depth_limited = True
                        continue
                    self._visit(u, nd, new_mode, phase, idx, v, containment, queue)
        return self.state

    def path_to(self, nid, limit=12):
        """Edge indices from the nearest seed to nid (seed first)."""
        out = []
        cur = nid
        seen = set()
        while cur is not None and cur not in seen and len(out) < limit:
            seen.add(cur)
            st = self.state.get(cur)
            if st is None or st.get("seed"):
                break
            out.append((st["via"], cur, st.get("containment")))
            cur = st["prev"]
        out.reverse()
        return out


def classify(st):
    if st.get("seed"):
        return "changed"
    if st["phase"] == 2:
        return "potential_runtime"
    if st["depth"] <= 0:
        return "changed"
    return "direct" if st["depth"] == 1 else "transitive"


def aggregate_files(graph, state, changed_paths):
    """Group impacted nodes by file. Changed files are excluded (they are reported as changes)."""
    order = {"direct": 0, "transitive": 1, "potential_runtime": 2}
    files = {}
    for nid, st in state.items():
        node = graph.nodes.get(nid)
        if node is None:
            continue
        cls = classify(st)
        if cls == "changed":
            continue
        if node["kind"] not in ("file", "symbol", "test", "route"):
            continue
        path = node.get("path")
        if not path or path in changed_paths or node["attrs"].get("ghost"):
            continue
        entry = files.get(path)
        if entry is None:
            entry = {"path": path, "class": cls, "depth": st["depth"], "best": nid, "nodes": [], "mode": st["mode"],
                     "test": False}
            files[path] = entry
        if order[cls] < order[entry["class"]] or (cls == entry["class"] and st["depth"] < entry["depth"]):
            entry.update(**{"class": cls, "depth": st["depth"], "best": nid})
        if STRENGTH[st["mode"]] > STRENGTH[entry["mode"]]:
            entry["mode"] = st["mode"]
        if node["kind"] != "file":
            entry["nodes"].append(nid)
        if node["kind"] == "test" or graph.nodes.get(file_id(path), {}).get("attrs", {}).get("test"):
            entry["test"] = True
    return files


def external_consumers(graph, state, facts, linker):
    """Impacted public surfaces whose consumers cannot be verified locally."""
    out = []
    touched = {nid for nid, st in state.items()}
    for nid in sorted(graph.nodes):
        node = graph.nodes[nid]
        if node["kind"] != "module" or not node["attrs"].get("published"):
            continue
        manifest = node.get("path")
        pkg_dir = posixpath.dirname(manifest) if manifest else ""
        if manifest and manifest.endswith("package.json"):
            entry = None
            for idx in graph.out.get(nid, ()):
                e = graph.edges[idx]
                if e["provenance"]["rule"] == "package_entry":
                    entry = graph.nodes[e["dst"]]["path"]
            if not entry:
                continue
            exports = (facts.get(entry) or {}).get("exports", {})
            for name in sorted(exports):
                target = linker.js_name(entry, name)
                if target and target in touched:
                    out.append({"surface": "package_export", "package": node["name"], "export": name, "node": target,
                                "entry": entry, "reason": "exported from the published package entry %s" % entry})
        else:
            public = {}
            for rel, f in facts.items():
                if not rel.endswith("__init__.py") or (pkg_dir and not rel.startswith(pkg_dir + "/")):
                    continue
                if f.get("lang") != "python" or f.get("is_test"):
                    continue
                names = list(f.get("all") or [])
                if f.get("all") is None:
                    for imp in f.get("imports", []):
                        if imp.get("scope") == "<module>" and imp.get("kind") == "from":
                            names.extend(local for _n, local in (imp.get("names") or []) if local != "*")
                    names.extend(s["name"] for s in f.get("symbols", []) if not s.get("parent"))
                for name in names:
                    if name.startswith("_"):
                        continue
                    target = linker.py_name(rel, name)
                    if target and target.startswith("sym:"):
                        public.setdefault(target, (rel, name))
            for t in sorted(touched):
                if t in public:
                    rel, name = public[t]
                    out.append({"surface": "package_export", "package": node["name"], "export": name, "node": t,
                                "entry": rel, "reason": "re-exported by %s in the published Python package %s"
                                % (rel, node["name"])})
    for t in sorted(touched):
        tn = graph.nodes.get(t)
        if tn and tn["kind"] == "route":
            out.append({"surface": "http_route", "package": None, "export": tn["name"], "node": t,
                        "entry": tn.get("path"),
                        "reason": "HTTP route; clients outside this repository cannot be enumerated"})
    seen = set()
    unique = []
    for item in out:
        key = (item["surface"], item["node"], item.get("package"))
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique
