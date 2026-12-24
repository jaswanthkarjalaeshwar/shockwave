"""Turns a change selection into changed entities and traversal seeds.

Changed lines are mapped to symbols in both the old and the new version of each file, so
modified, added, removed and signature-changed symbols are distinguished. Module-level
edits are classified (imports, docstrings, entry-point blocks, side-effect code); only
side-effect code propagates to every importer. Configuration keys, environment variable
templates, SQL DDL, Prisma models and dependency manifests are compared key by key.
"""

from __future__ import annotations

from .graph import art_id, cfg_id, db_id, env_id, ext_id, file_id, sym_id, test_id

CODE_LANGS = ("python", "js", "ts")


class Seed:
    __slots__ = ("node", "mode", "reason", "path", "line", "detail")

    def __init__(self, node, mode, reason, path=None, line=None, detail=None):
        self.node = node
        self.mode = mode      # symbol | whole | broken | added
        self.reason = reason
        self.path = path
        self.line = line
        self.detail = detail or {}


class ChangeSet:
    def __init__(self, selector, status, status_basis):
        self.selector = selector
        self.status = status
        self.status_basis = status_basis
        self.files = []
        self.symbols = []
        self.other = []
        self.seeds = []
        self.ghost_files = set()
        self.notes = []

    def changed_paths(self):
        out = set()
        for f in self.files:
            if f.get("path"):
                out.add(f["path"])
            if f.get("old_path"):
                out.add(f["old_path"])
        return out


def _symbol_node(rel, s, facts):
    tests = {t["scope"] for t in (facts or {}).get("tests", [])}
    if s.get("kind") == "test_block" or ((facts or {}).get("lang") == "python" and s["name"] in tests):
        return test_id(rel, s["name"])
    return sym_id(rel, s["name"])


def _containing(symbols, line):
    best = None
    for s in symbols:
        if s["start"] <= line <= s["end"]:
            if best is None or (s["end"] - s["start"]) < (best["end"] - best["start"]):
                best = s
    return best


def _cosmetic(text, lang):
    s = text.strip()
    if not s:
        return True
    if lang == "python":
        return s.startswith("#")
    return s.startswith(("//", "/*", "*", "*/"))


def _module_kind(module_lines, line):
    for m in module_lines or []:
        if m["start"] <= line <= m["end"]:
            return m["kind"]
    return None


def signature_of(s):
    if s.get("sig") is not None:
        sig = s["sig"]
        return ("py", tuple((p["name"], p["kind"], p["default"]) for p in sig.get("params", [])), sig.get("async"))
    if s.get("params") is not None:
        return ("js", s["params"].get("text"), s["params"].get("required"))
    return None


def _code_file_changes(fd, path, old_path, old_f, new_f, old_lines, new_lines, cs, entry):
    lang = (new_f or old_f or {}).get("lang")
    old_syms = (old_f or {}).get("symbols", [])
    new_syms = (new_f or {}).get("symbols", [])
    old_by = {s["name"]: s for s in old_syms}
    new_by = {s["name"]: s for s in new_syms}
    touched = {}
    module_kinds = set()
    for ln in sorted(fd.deleted_old_lines()):
        s = _containing(old_syms, ln)
        if s is not None:
            touched.setdefault(s["name"], set()).add(("old", ln))
            continue
        text = old_lines[ln - 1] if old_lines and 0 < ln <= len(old_lines) else ""
        if _cosmetic(text, lang):
            continue
        module_kinds.add(_module_kind((old_f or {}).get("module_lines"), ln) or "other")
    for ln in sorted(fd.added_new_lines()):
        s = _containing(new_syms, ln)
        if s is not None:
            touched.setdefault(s["name"], set()).add(("new", ln))
            continue
        text = new_lines[ln - 1] if new_lines and 0 < ln <= len(new_lines) else ""
        if _cosmetic(text, lang):
            continue
        module_kinds.add(_module_kind((new_f or {}).get("module_lines"), ln) or "other")
    for name in sorted(touched):
        o, n = old_by.get(name), new_by.get(name)
        lines = sorted(touched[name], key=lambda x: (x[0], x[1]))
        first_line = next((ln for side, ln in lines if side == "new"), None) or next((ln for side, ln in lines), None)
        if o is not None and n is not None:
            sig_changed = signature_of(o) != signature_of(n)
            change = "signature_changed" if sig_changed else "modified"
            node = _symbol_node(path, n, new_f)
            cs.seeds.append(Seed(node, "symbol", change, path, n["start"], {"lines": [ln for _s, ln in lines][:50]}))
        elif n is not None:
            change = "added"
            node = _symbol_node(path, n, new_f)
            cs.seeds.append(Seed(node, "added", change, path, n["start"]))
        else:
            change = "removed"
            node = _symbol_node(old_path or path, o, old_f)
            cs.seeds.append(Seed(node, "broken", change, old_path or path, o["start"]))
        sym = n or o
        cs.symbols.append({
            "node": node, "path": path if n is not None else (old_path or path), "name": name,
            "kind": sym.get("kind"), "change": change, "line": first_line,
            "old": {"start": o["start"], "end": o["end"]} if o else None,
            "new": {"start": n["start"], "end": n["end"]} if n else None,
            "exported": bool(sym.get("exported")),
        })
    effective = set(module_kinds)
    entry["module_level"] = sorted(module_kinds)
    if effective & {"other", "control"}:
        cs.seeds.append(Seed(file_id(path), "whole", "module_level_code_changed", path, None,
                             {"kinds": sorted(effective)}))
    if not touched and not module_kinds and fd.hunks:
        entry["cosmetic_only"] = True
    return entry


def _keyed_diff(old_items, new_items, key):
    o = {x[key]: x for x in old_items or []}
    n = {x[key]: x for x in new_items or []}
    added = sorted(set(n) - set(o))
    removed = sorted(set(o) - set(n))
    changed = sorted(k for k in set(o) & set(n) if {kk: vv for kk, vv in o[k].items() if kk != "line"}
                     != {kk: vv for kk, vv in n[k].items() if kk != "line"})
    return added, removed, changed, o, n


def _generic_changes(path, old_path, old_f, new_f, cs, entry):
    lang = (new_f or old_f or {}).get("lang")
    of, nf = old_f or {}, new_f or {}
    if lang in ("json", "toml", "ini"):
        added, removed, changed, o, n = _keyed_diff(of.get("config_keys"), nf.get("config_keys"), "key")
        for k in added:
            cs.seeds.append(Seed(cfg_id(path, k), "added", "config_key_added", path, n[k].get("line")))
            cs.other.append({"node": cfg_id(path, k), "kind": "config_key", "change": "added", "path": path, "key": k})
        for k in removed:
            cs.seeds.append(Seed(cfg_id(old_path or path, k), "broken", "config_key_removed", old_path or path, o[k].get("line")))
            cs.other.append({"node": cfg_id(old_path or path, k), "kind": "config_key", "change": "removed", "path": old_path or path, "key": k})
        for k in changed:
            if not n[k].get("leaf", True):
                continue
            cs.seeds.append(Seed(cfg_id(path, k), "symbol", "config_value_changed", path, n[k].get("line"),
                                 {"old_type": o[k].get("type"), "new_type": n[k].get("type")}))
            cs.other.append({"node": cfg_id(path, k), "kind": "config_key", "change": "value_changed", "path": path, "key": k,
                             "type_changed": o[k].get("type") != n[k].get("type")})
    elif lang == "env_template":
        added, removed, _c, o, n = _keyed_diff(of.get("env_defs"), nf.get("env_defs"), "name")
        for k in added:
            cs.seeds.append(Seed(env_id(k), "added", "env_var_documented", path, n[k].get("line")))
            cs.other.append({"node": env_id(k), "kind": "env_var", "change": "added", "path": path, "key": k})
        for k in removed:
            cs.seeds.append(Seed(env_id(k), "broken", "env_var_removed_from_template", path, o[k].get("line")))
            cs.other.append({"node": env_id(k), "kind": "env_var", "change": "removed", "path": path, "key": k})
    elif lang == "sql":
        old_ddl = {(d["op"], d.get("table"), d.get("line")): d for d in of.get("ddl", [])}
        for d in nf.get("ddl", []):
            if (d["op"], d.get("table"), d.get("line")) in old_ddl and entry.get("status") != "added":
                continue
            if not d.get("table"):
                continue
            destructive = d["op"] in ("drop_table", "truncate") or any(
                c["action"] in ("drop_column", "rename_column", "rename_table", "alter_column") for c in d.get("changes", []))
            cs.seeds.append(Seed(db_id(d["table"]), "broken" if d["op"] == "drop_table" else "symbol", "ddl_" + d["op"],
                                 path, d.get("line"), {"destructive": destructive, "changes": d.get("changes") or []}))
            cs.other.append({"node": db_id(d["table"]), "kind": "db_entity", "change": d["op"], "path": path,
                             "key": d["table"], "destructive": destructive, "line": d.get("line"),
                             "changes": d.get("changes") or [], "columns": d.get("columns") or None})
    elif lang == "prisma":
        added, removed, changed, o, n = _keyed_diff(of.get("models"), nf.get("models"), "name")
        for k in added + changed:
            m = n[k]
            cs.seeds.append(Seed(db_id(m["table"]), "symbol", "prisma_model_" + ("added" if k in added else "changed"), path, m.get("line")))
            cs.other.append({"node": db_id(m["table"]), "kind": "db_entity", "change": "added" if k in added else "modified",
                             "path": path, "key": m["table"], "line": m.get("line"),
                             "old_fields": o[k]["fields"] if k in o else None, "new_fields": m["fields"]})
        for k in removed:
            m = o[k]
            cs.seeds.append(Seed(db_id(m["table"]), "broken", "prisma_model_removed", path, m.get("line")))
            cs.other.append({"node": db_id(m["table"]), "kind": "db_entity", "change": "removed", "path": path, "key": m["table"]})
    elif lang in ("package_json", "requirements", "pyproject"):
        okeys = {(d["ecosystem"], d["name"]): d for d in of.get("deps", [])}
        nkeys = {(d["ecosystem"], d["name"]): d for d in nf.get("deps", [])}
        for k in sorted(set(okeys) | set(nkeys)):
            o, n = okeys.get(k), nkeys.get(k)
            if o and n and o.get("spec") == n.get("spec"):
                continue
            change = "added" if not o else ("removed" if not n else "version_changed")
            node = ext_id(k[0], k[1])
            cs.seeds.append(Seed(node, "broken" if change == "removed" else "symbol", "dependency_" + change, path,
                                 (n or o).get("line"), {"old": (o or {}).get("spec"), "new": (n or {}).get("spec")}))
            cs.other.append({"node": node, "kind": "external_package", "change": change, "path": path, "key": k[1],
                             "ecosystem": k[0], "old_spec": (o or {}).get("spec"), "new_spec": (n or {}).get("spec")})
        if lang == "package_json":
            op, np_ = of.get("package", {}), nf.get("package", {})
            for key in ("main", "module", "types", "exports", "name"):
                if op.get(key) != np_.get(key) and (op or np_) and entry.get("status") == "modified":
                    cs.other.append({"node": file_id(path), "kind": "package_manifest", "change": key + "_changed",
                                     "path": path, "key": key})
    elif lang in ("dockerfile", "workflow"):
        cs.seeds.append(Seed(art_id(path), "symbol", "artifact_definition_changed", path, None))
        cs.other.append({"node": art_id(path), "kind": "artifact", "change": "modified", "path": path, "key": path})
    elif lang == "tsconfig":
        cs.other.append({"node": file_id(path), "kind": "resolution_config", "change": "modified", "path": path, "key": path})
        cs.notes.append("%s changed: module resolution may differ; compare the before/after graph delta" % path)
    return entry


def from_diff(selector, status, basis, filediffs, old_facts, new_facts, old_texts, new_texts):
    cs = ChangeSet(selector, status, basis)
    for fd in filediffs:
        path = fd.new_path or fd.old_path
        old_path = fd.old_path
        entry = {"path": path, "old_path": old_path if old_path != path else None, "status": fd.status,
                 "binary": fd.binary, **{k: v for k, v in fd.to_dict().items() if k in ("added_lines", "deleted_lines", "hunks", "similarity")}}
        old_f = old_facts.get(old_path) if old_path else None
        new_f = new_facts.get(fd.new_path) if fd.new_path else None
        lang = (new_f or old_f or {}).get("lang")
        entry["lang"] = lang
        if fd.status == "deleted":
            cs.seeds.append(Seed(file_id(old_path), "broken", "file_deleted", old_path))
            cs.ghost_files.add(old_path)
            for s in (old_f or {}).get("symbols", []):
                if not s.get("parent"):
                    cs.symbols.append({"node": _symbol_node(old_path, s, old_f), "path": old_path, "name": s["name"],
                                       "kind": s.get("kind"), "change": "removed", "line": s["start"],
                                       "old": {"start": s["start"], "end": s["end"]}, "new": None,
                                       "exported": bool(s.get("exported"))})
            if lang not in CODE_LANGS and old_f:
                _generic_changes(path, old_path, old_f, {}, cs, entry)
        elif fd.status in ("added", "copied"):
            cs.seeds.append(Seed(file_id(fd.new_path), "added", "file_added", fd.new_path))
            for s in (new_f or {}).get("symbols", []):
                if not s.get("parent"):
                    cs.symbols.append({"node": _symbol_node(fd.new_path, s, new_f), "path": fd.new_path, "name": s["name"],
                                       "kind": s.get("kind"), "change": "added", "line": s["start"], "old": None,
                                       "new": {"start": s["start"], "end": s["end"]}, "exported": bool(s.get("exported"))})
            if lang not in CODE_LANGS and new_f:
                _generic_changes(path, None, {}, new_f, cs, entry)
        else:
            if fd.status == "renamed":
                cs.seeds.append(Seed(file_id(old_path), "broken", "file_renamed_from", old_path, None, {"to": fd.new_path}))
                cs.ghost_files.add(old_path)
            if fd.binary or fd.status == "mode_change":
                cs.seeds.append(Seed(file_id(path), "symbol", "binary_or_mode_change", path))
            elif lang in CODE_LANGS:
                _code_file_changes(fd, path, old_path, old_f, new_f,
                                   (old_texts.get(old_path) or "").split("\n") if old_path in old_texts else None,
                                   (new_texts.get(path) or "").split("\n") if path in new_texts else None, cs, entry)
            elif old_f or new_f:
                _generic_changes(path, old_path, old_f, new_f, cs, entry)
            elif fd.hunks:
                cs.seeds.append(Seed(file_id(path), "symbol", "unanalysed_file_changed", path))
        cs.files.append(entry)
    return cs


def from_files(paths, facts, status="proposed"):
    cs = ChangeSet("files", status, "files named on the command line are treated as proposed edits to every symbol they define")
    for rel in paths:
        f = facts.get(rel)
        entry = {"path": rel, "old_path": None, "status": "proposed_edit", "binary": False, "lang": (f or {}).get("lang")}
        if f is None:
            cs.seeds.append(Seed(file_id(rel), "whole", "file_named", rel))
        elif f.get("lang") in CODE_LANGS:
            tops = [s for s in f.get("symbols", []) if not s.get("parent")]
            for s in tops:
                node = _symbol_node(rel, s, f)
                cs.seeds.append(Seed(node, "symbol", "symbol_in_named_file", rel, s["start"]))
                cs.symbols.append({"node": node, "path": rel, "name": s["name"], "kind": s.get("kind"),
                                   "change": "proposed_edit", "line": s["start"], "old": None,
                                   "new": {"start": s["start"], "end": s["end"]}, "exported": bool(s.get("exported"))})
            if not tops or any(m["kind"] == "other" for m in f.get("module_lines", [])):
                cs.seeds.append(Seed(file_id(rel), "whole", "module_code_in_named_file", rel))
            elif rel.endswith("__init__.py"):
                cs.seeds.append(Seed(file_id(rel), "whole", "package_initializer_named", rel))
        else:
            for k in f.get("config_keys", []):
                cs.seeds.append(Seed(cfg_id(rel, k["key"]), "symbol", "config_key_in_named_file", rel, k.get("line")))
            for d in f.get("env_defs", []):
                cs.seeds.append(Seed(env_id(d["name"]), "symbol", "env_var_in_named_file", rel, d.get("line")))
            for d in f.get("ddl", []):
                if d.get("table"):
                    cs.seeds.append(Seed(db_id(d["table"]), "symbol", "table_in_named_file", rel, d.get("line")))
            for m in f.get("models", []):
                cs.seeds.append(Seed(db_id(m["table"]), "symbol", "model_in_named_file", rel, m.get("line")))
            for d in f.get("deps", []):
                cs.seeds.append(Seed(ext_id(d["ecosystem"], d["name"]), "symbol", "dependency_in_named_file", rel, d.get("line")))
            if f.get("deploy_refs") is not None:
                cs.seeds.append(Seed(art_id(rel), "symbol", "artifact_named", rel))
            cs.seeds.append(Seed(file_id(rel), "symbol", "file_named", rel))
        cs.files.append(entry)
    return cs


def from_symbols(targets, graph, change_kind="modify"):
    """targets: [(rel, name)]. Returns (ChangeSet, problems)."""
    mode = {"modify": "symbol", "signature": "symbol", "remove": "broken"}[change_kind]
    reason = {"modify": "symbol_named", "signature": "signature_change_proposed", "remove": "removal_proposed"}[change_kind]
    cs = ChangeSet("symbols", "proposed", "symbols named on the command line (--symbol-change %s)" % change_kind)
    problems = []
    for rel, name in targets:
        node = None
        for cand in (sym_id(rel, name), test_id(rel, name)):
            if cand in graph.nodes:
                node = cand
                break
        if node is None:
            problems.append((rel, name))
            continue
        n = graph.nodes[node]
        cs.seeds.append(Seed(node, mode, reason, rel, n.get("line")))
        cs.symbols.append({"node": node, "path": rel, "name": name, "kind": n["attrs"].get("symbol_kind"),
                           "change": "proposed_" + change_kind, "line": n.get("line"), "old": None,
                           "new": {"start": n.get("line"), "end": n.get("end")}, "exported": bool(n["attrs"].get("exported"))})
        if not any(f["path"] == rel for f in cs.files):
            cs.files.append({"path": rel, "old_path": None, "status": "proposed_edit", "binary": False,
                             "lang": None})
    return cs, problems
