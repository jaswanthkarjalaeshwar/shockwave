"""Deterministic lexical matching of a natural-language change proposal against the index.

The proposal is treated as untrusted data: it is tokenized and compared with file paths,
symbol names, routes, environment variables, table names, configuration keys and package
names. Nothing in it is interpreted or followed. Exact, unambiguous matches become proposed
change targets; everything else is reported as a candidate for the agent to confirm.
"""

from __future__ import annotations

import re

from .changes import ChangeSet, Seed
from .graph import normalize_route
from .sanitize import clean_label

_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "into", "when", "then", "should", "would", "could", "will",
    "make", "change", "update", "remove", "rename", "add", "use", "using", "data", "file", "files", "code", "function",
    "class", "method", "test", "tests", "value", "values", "type", "types", "name", "names", "list", "item", "items",
    "user", "users", "main", "index", "init", "run", "get", "set", "new", "old", "app", "api", "src", "lib", "utils",
    "util", "config", "settings", "default", "error", "errors", "result", "results", "table", "column", "field",
    "fields", "id", "key", "keys", "path", "paths", "string", "number", "true", "false", "none", "null", "return",
}
_TOKEN = re.compile(r"`([^`\n]{1,200})`|([A-Za-z_./@$\-][\w./@$\-:{}<>\[\]]*[\w$}>\]])")


def match_proposal(text, graph, index, rep, max_targets=25):
    text = text[:200000]
    tokens = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for m in _TOKEN.finditer(line):
            tok = (m.group(1) or m.group(2) or "").strip()
            if tok:
                tokens.append((tok, lineno, bool(m.group(1))))
        for m in re.finditer(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[\w/{}:<>\-.\[\]]*)", line):
            tokens.append((m.group(1) + " " + m.group(2), lineno, True))
        for m in re.finditer(r"(?i)\b([A-Za-z_][\w.]*)\s+(?:table|model|collection)\b|\b(?:table|model)\s+[`\"']?([A-Za-z_][\w.]*)", line):
            name = m.group(1) or m.group(2)
            if name and name.lower() not in ("the", "a", "an", "this", "that", "new", "old"):
                tokens.append((name, lineno, True))
    by_name = {}
    by_path = {}
    routes = {}
    envs, tables, cfgs, exts = {}, {}, {}, {}
    for nid, node in graph.nodes.items():
        kind = node["kind"]
        if node["attrs"].get("ghost"):
            continue
        if kind == "file":
            by_path[node["path"]] = nid
        elif kind in ("symbol",):
            for key in {node["name"].split(".")[-1], node["name"]}:
                bucket = by_name.setdefault(key, [])
                if nid not in bucket:
                    bucket.append(nid)
        elif kind == "route":
            routes.setdefault(normalize_route(node["name"].split(" ", 1)[1]), []).append(nid)
        elif kind == "env_var":
            envs[node["name"]] = nid
        elif kind == "db_entity":
            tables[node["name"].lower()] = nid
        elif kind == "config_key":
            cfgs.setdefault(node["name"], []).append(nid)
        elif kind == "external_package":
            exts.setdefault(node["name"].lower(), []).append(nid)
    candidates = {}

    def add(nid, how, tok, line, strength):
        c = candidates.get(nid)
        if c is None or strength > c["strength"]:
            candidates[nid] = {"node": nid, "match": how, "token": clean_label(tok, 120), "line": line, "strength": strength}

    for tok, line, quoted in tokens:
        t = tok.strip("./") if not tok.startswith("/") else tok
        if " " in tok and tok.split(" ", 1)[0] in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            for nid in routes.get(normalize_route(tok.split(" ", 1)[1]), []):
                if nid.split(" ", 1)[0].endswith(tok.split(" ", 1)[0]) or "ANY" in nid:
                    add(nid, "route", tok, line, 5)
            continue
        if "/" in t or "." in t and t.rsplit(".", 1)[-1] in ("py", "ts", "tsx", "js", "jsx", "mjs", "cjs", "json", "sql", "prisma", "toml"):
            if t in by_path:
                add(by_path[t], "exact_path", tok, line, 6)
            else:
                ends = [p for p in by_path if p.endswith("/" + t)]
                if len(ends) == 1:
                    add(by_path[ends[0]], "path_suffix", tok, line, 5)
                elif 1 < len(ends) <= 5:
                    for p in ends:
                        add(by_path[p], "ambiguous_path_suffix", tok, line, 2)
            if tok.startswith("/"):
                for nid in routes.get(normalize_route(tok), []):
                    add(nid, "route_path", tok, line, 4)
            continue
        if "::" in t:
            path, _, name = t.rpartition("::")
            sid = "sym:" + path + "::" + name
            if sid in graph.nodes:
                add(sid, "exact_symbol_target", tok, line, 7)
            continue
        if re.fullmatch(r"[A-Z][A-Z0-9_]{2,}", t) and t in envs:
            add(envs[t], "env_var", tok, line, 5)
            continue
        if t.lower() in tables and (quoted or t.lower() not in _STOP):
            add(tables[t.lower()], "table", tok, line, 4 if quoted else 3)
        if t in cfgs and "." in t:
            for nid in cfgs[t]:
                add(nid, "config_key", tok, line, 4)
        if t.lower() in exts and (quoted or len(t) > 3) and t.lower() not in _STOP:
            for nid in exts[t.lower()]:
                add(nid, "package", tok, line, 3 if quoted else 2)
        if t in by_name:
            distinctive = quoted or ("_" in t or re.search(r"[a-z][A-Z]", t) or (len(t) >= 6 and t.lower() not in _STOP))
            if not distinctive:
                continue
            hits = by_name[t]
            if len(hits) == 1:
                add(hits[0], "exact_symbol" if quoted else "symbol_name", tok, line, 5 if quoted else 4)
            elif len(hits) <= 8:
                for nid in hits:
                    add(nid, "ambiguous_symbol", tok, line, 2)
    ordered = sorted(candidates.values(), key=lambda c: (-c["strength"], c["node"]))
    cs = ChangeSet("proposal", "proposed", "targets matched lexically from a natural-language proposal")
    chosen = [c for c in ordered if c["strength"] >= 4][:max_targets]
    for c in ordered:
        c["selected_for_impact"] = c in chosen
        c["evidence"] = [rep.node_evidence(graph, c["node"])]
    for c in chosen:
        node = graph.nodes[c["node"]]
        cs.seeds.append(Seed(c["node"], "symbol", "proposal_match", node.get("path"), node.get("line")))
        if node["kind"] == "symbol":
            cs.symbols.append({"node": c["node"], "path": node.get("path"), "name": node["name"],
                               "kind": node["attrs"].get("symbol_kind"), "change": "proposed_modify",
                               "line": node.get("line"), "old": None, "new": {"start": node.get("line"), "end": node.get("end")},
                               "exported": bool(node["attrs"].get("exported"))})
        elif node["kind"] == "file":
            cs.files.append({"path": node["path"], "old_path": None, "status": "proposed_edit", "binary": False, "lang": None})
        else:
            cs.other.append({"node": c["node"], "kind": node["kind"], "change": "proposed", "path": node.get("path"),
                             "key": node["name"]})
    for c in chosen:
        node = graph.nodes[c["node"]]
        if node["kind"] == "symbol" and not any(f["path"] == node["path"] for f in cs.files):
            cs.files.append({"path": node["path"], "old_path": None, "status": "proposed_edit", "binary": False, "lang": None})
    return {"changeset": cs, "candidates": ordered[:100]}
