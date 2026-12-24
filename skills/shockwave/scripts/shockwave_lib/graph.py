"""Typed dependency graph.

Direction convention: every edge points from the dependent (src) to the dependency (dst):
"src relies on dst". Change impact therefore flows against edge direction. Each edge
carries provenance {adapter, rule, path, line} and certainty observed|inferred.
"""

from __future__ import annotations

import re
from collections import defaultdict

NODE_KINDS = ("file", "module", "symbol", "route", "test", "config_key", "env_var", "db_entity", "artifact",
              "external_package")
EDGE_KINDS = ("imports", "references", "calls", "exposes", "configures", "tests", "consumes", "deploys", "defines",
              "depends_on")

EDGE_READING = {
    "imports": "imports",
    "references": "references",
    "calls": "calls",
    "exposes": "is served by",
    "configures": "is configured by",
    "tests": "tests",
    "consumes": "consumes",
    "deploys": "deploys",
    "defines": "defines",
    "depends_on": "depends on",
}


def file_id(rel):
    return "file:" + rel


def sym_id(rel, name):
    return "sym:" + rel + "::" + name


def test_id(rel, name):
    return "test:" + rel + "::" + name


def env_id(name):
    return "env:" + name


def cfg_id(rel, key):
    return "cfg:" + rel + "#" + key


def db_id(table):
    return "db:" + table.lower()


def ext_id(eco, name):
    return "ext:" + eco + ":" + name


def art_id(rel):
    return "artifact:" + rel


def mod_id(eco, name):
    return "module:" + eco + ":" + name


_PARAM = re.compile(r"\{[^}/]*\}|<[^>/]*>|:[A-Za-z_][\w]*\??|\[\.{0,3}[^\]/]*\]|\$\{[^}]*\}|\*")


def normalize_route(path: str) -> str:
    p = (path or "").strip()
    if not p.startswith("/"):
        p = "/" + p
    p = _PARAM.sub("{}", p)
    p = re.sub(r"/{2,}", "/", p)
    if len(p) > 1:
        p = p.rstrip("/")
    return p or "/"


def route_id(method, path):
    return "route:" + (method or "ANY").upper() + " " + normalize_route(path)


class Graph:
    def __init__(self):
        self.nodes = {}
        self.edges = []
        self._keys = {}
        self.inc = defaultdict(list)
        self.out = defaultdict(list)

    def add_node(self, nid, kind, name, path=None, line=None, end=None, **attrs):
        node = self.nodes.get(nid)
        if node is None:
            node = {"id": nid, "kind": kind, "name": name, "path": path, "line": line, "end": end, "attrs": {}}
            self.nodes[nid] = node
        for k, v in attrs.items():
            if v is not None:
                node["attrs"][k] = v
        return nid

    def add_edge(self, src, dst, kind, certainty, adapter, rule, path=None, line=None, **attrs):
        if src == dst:
            return None
        key = (src, dst, kind, rule)
        idx = self._keys.get(key)
        if idx is not None:
            edge = self.edges[idx]
            edge["count"] += 1
            if line is not None and (edge["provenance"]["line"] is None or line < edge["provenance"]["line"]):
                edge["provenance"]["line"] = line
            for k, v in attrs.items():
                if k == "names" and isinstance(v, list):
                    merged = edge["attrs"].setdefault("names", [])
                    for item in v:
                        if item not in merged:
                            merged.append(item)
            return idx
        edge = {"src": src, "dst": dst, "kind": kind, "certainty": certainty,
                "provenance": {"adapter": adapter, "rule": rule, "path": path, "line": line},
                "attrs": {k: v for k, v in attrs.items() if v is not None}, "count": 1}
        idx = len(self.edges)
        self.edges.append(edge)
        self._keys[key] = idx
        self.inc[dst].append(idx)
        self.out[src].append(idx)
        return idx

    def node_file(self, nid):
        node = self.nodes.get(nid)
        return node.get("path") if node else None

    def stats(self):
        kinds = defaultdict(int)
        for n in self.nodes.values():
            kinds[n["kind"]] += 1
        ekinds = defaultdict(int)
        cert = defaultdict(int)
        for e in self.edges:
            ekinds[e["kind"]] += 1
            cert[e["certainty"]] += 1
        return {"nodes": len(self.nodes), "edges": len(self.edges), "node_kinds": dict(sorted(kinds.items())),
                "edge_kinds": dict(sorted(ekinds.items())), "edge_certainty": dict(sorted(cert.items()))}

    def export(self):
        nodes = [self.nodes[k] for k in sorted(self.nodes)]
        edges = sorted(self.edges, key=lambda e: (e["src"], e["dst"], e["kind"], e["provenance"]["rule"]))
        return {"nodes": nodes, "edges": edges, "stats": self.stats()}
