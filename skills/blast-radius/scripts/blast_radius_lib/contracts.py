"""Contract drift: changes to interfaces other code or other systems rely on.

Each item is marked ``supported`` (derived from parsed structure: Python AST signatures,
decorators, class fields, ``__all__``, parsed configuration keys) or ``heuristic`` (token-based
JS/TS parameters, exports and type fields, regex-parsed SQL, name-based event detection), and
classified as breaking, potentially_breaking, compatible or informational.
"""

from __future__ import annotations

import re

from .graph import normalize_route
from .sanitize import clean_label
from .util import stable_id

_EVENT = re.compile(r"(Event|Message|Payload|Command|Notification)s?$")


def _sig_items(o, n):
    items = []
    op = {p["name"]: p for p in o.get("params", [])}
    np_ = {p["name"]: p for p in n.get("params", [])}
    for name, p in op.items():
        if name not in np_ and p["kind"] not in ("var_pos", "var_kw"):
            items.append(("breaking", "parameter '%s' removed" % name))
        elif name not in np_:
            items.append(("breaking", "variadic parameter '%s' removed" % name))
    for name, p in np_.items():
        if name in op:
            continue
        if p["kind"] in ("var_pos", "var_kw"):
            items.append(("compatible", "now accepts variadic '%s'" % name))
        elif not p["default"]:
            items.append(("breaking", "new required %s parameter '%s'" % ("keyword-only" if p["kind"] == "kwonly" else "positional", name)))
        else:
            items.append(("compatible", "new optional parameter '%s'" % name))
    for name in op:
        if name not in np_:
            continue
        a, b = op[name], np_[name]
        if a["default"] and not b["default"]:
            items.append(("breaking", "default removed for '%s'" % name))
        if a["kind"] != b["kind"]:
            if a["kind"] in ("pos", "posonly") and b["kind"] == "kwonly":
                items.append(("breaking", "'%s' became keyword-only" % name))
            elif a["kind"] == "pos" and b["kind"] == "posonly":
                items.append(("breaking", "'%s' became positional-only" % name))
            else:
                items.append(("potentially_breaking", "'%s' changed from %s to %s" % (name, a["kind"], b["kind"])))
        if (a.get("annotation") or "") != (b.get("annotation") or ""):
            items.append(("potentially_breaking", "type annotation of '%s' changed" % name))
    old_pos = [p["name"] for p in o.get("params", []) if p["kind"] in ("posonly", "pos") and p["name"] in np_]
    new_pos = [p["name"] for p in n.get("params", []) if p["kind"] in ("posonly", "pos") and p["name"] in op]
    if old_pos != new_pos:
        items.append(("breaking", "positional parameter order changed"))
    if (o.get("returns") or "") != (n.get("returns") or ""):
        items.append(("potentially_breaking", "return annotation changed"))
    if bool(o.get("async")) != bool(n.get("async")):
        items.append(("breaking", "changed between async and sync"))
    return items


def _js_param_items(o, n):
    if not o or not n or o.get("text") == n.get("text"):
        return []
    if n.get("required", 0) > o.get("required", 0):
        return [("potentially_breaking", "required parameters %d -> %d" % (o.get("required", 0), n.get("required", 0)))]
    if n.get("count", 0) < o.get("count", 0):
        return [("potentially_breaking", "parameters %d -> %d" % (o.get("count", 0), n.get("count", 0)))]
    return [("informational", "parameter list changed")]


def _field_items(of, nf, lang):
    items = []
    a = {f["name"]: f for f in of or []}
    b = {f["name"]: f for f in nf or []}
    for name in sorted(set(a) - set(b)):
        items.append(("breaking", "field '%s' removed" % name))
    for name in sorted(set(b) - set(a)):
        f = b[name]
        if lang == "python":
            required = "annotation" in f and not f.get("default")
        else:
            required = not f.get("optional")
        if required:
            items.append(("potentially_breaking" if lang != "python" else "breaking", "new required field '%s'" % name))
        else:
            items.append(("compatible", "new optional field '%s'" % name))
    for name in sorted(set(a) & set(b)):
        x, y = a[name], b[name]
        if lang != "python" and x.get("optional") and not y.get("optional"):
            items.append(("breaking", "field '%s' became required" % name))
        elif lang != "python" and not x.get("optional") and y.get("optional"):
            items.append(("potentially_breaking", "field '%s' became optional" % name))
        tx, ty = x.get("type") or x.get("annotation") or x.get("call"), y.get("type") or y.get("annotation") or y.get("call")
        if (tx or "") != (ty or ""):
            items.append(("potentially_breaking", "type of field '%s' changed" % name))
        if lang == "python" and x.get("default") and not y.get("default") and "annotation" in y:
            items.append(("breaking", "default removed for field '%s'" % name))
    return items


def _major(spec):
    m = re.search(r"(\d+)", spec or "")
    return int(m.group(1)) if m else None


def contract_drift(graph, cs, old_facts, new_facts, report):
    out = []

    def add(category, subject, support, compat, description, evidence, details=None):
        out.append({"id": stable_id("C", category, subject, description), "category": category,
                    "subject": clean_label(subject, 200), "support": support, "compatibility": compat,
                    "description": clean_label(description, 300), "evidence": [e for e in evidence if e],
                    "details": details or {}})

    for sym in cs.symbols:
        path, name, change = sym["path"], sym["name"], sym["change"]
        subject = "%s::%s" % (path, name)
        ev = list(sym.get("evidence") or [])
        nf = new_facts.get(path) or {}
        of_path = next((f.get("old_path") or f.get("path") for f in cs.files if f.get("path") == path), path)
        of = old_facts.get(of_path) or {}
        lang = nf.get("lang") or of.get("lang")
        support = "supported" if lang == "python" else "heuristic"
        o = next((s for s in of.get("symbols", []) if s["name"] == name), None)
        n = next((s for s in nf.get("symbols", []) if s["name"] == name), None)
        if change == "removed" and sym.get("exported"):
            add("export", subject, support, "breaking", "public %s removed" % (sym.get("kind") or "symbol"), ev)
            continue
        if change == "proposed_remove":
            add("export", subject, "supported" if lang == "python" else "heuristic", "breaking",
                "proposed removal of %s" % name, ev)
            continue
        if change == "proposed_signature":
            add("function_signature", subject, support, "potentially_breaking", "proposed signature change", ev)
            continue
        if not (o and n):
            continue
        if o.get("sig") is not None and n.get("sig") is not None:
            for compat, desc in _sig_items(o["sig"], n["sig"]):
                add("function_signature", subject, "supported", compat, desc, ev)
        elif o.get("params") is not None or n.get("params") is not None:
            for compat, desc in _js_param_items(o.get("params"), n.get("params")):
                add("function_signature", subject, "heuristic", compat, desc, ev)
        if o.get("fields") or n.get("fields"):
            tags = set(n.get("tags") or []) | ({"orm"} if n.get("orm") else set())
            if lang == "python" and not (tags & {"pydantic", "dataclass", "typeddict", "orm"}):
                pass
            else:
                category = "event_payload" if _EVENT.search(name) else ("db_schema" if n.get("orm") else "data_shape")
                f_support = "supported" if lang == "python" and category != "event_payload" else "heuristic"
                for compat, desc in _field_items(o.get("fields"), n.get("fields"), lang):
                    add(category, subject, f_support, compat, desc, ev)
        old_auth = set(o.get("auth") or [])
        new_auth = set(n.get("auth") or [])
        for marker in sorted(old_auth - new_auth):
            add("auth", subject, "supported" if lang == "python" else "heuristic", "breaking",
                "authentication or authorization marker removed: %s" % marker, ev)
        for marker in sorted(new_auth - old_auth):
            add("auth", subject, "supported" if lang == "python" else "heuristic", "informational",
                "authentication or authorization marker added: %s" % marker, ev)

    for f in cs.files:
        path = f.get("path")
        old_path = f.get("old_path") or path
        nf = new_facts.get(path) or {}
        of = old_facts.get(old_path) or {}
        lang = nf.get("lang") or of.get("lang")
        if lang not in ("python", "js", "ts"):
            continue
        support = "supported" if lang == "python" else "heuristic"
        if lang in ("js", "ts") and of and nf:
            for name in sorted(set(of.get("exports", {})) - set(nf.get("exports", {}))):
                add("export", "%s export %s" % (path, name), "heuristic", "breaking", "export '%s' removed" % name,
                    [report.add_evidence("changed_file", path, None, {"reason": "export_removed", "node": name}, text="")])
        if lang == "python" and of.get("all") is not None and nf.get("all") is not None:
            for name in sorted(set(of["all"]) - set(nf["all"])):
                add("export", "%s __all__" % path, "supported", "breaking", "'%s' removed from __all__" % name, [])
        old_routes = {(m, normalize_route(r["path"])): r for r in of.get("routes", []) for m in (r.get("methods") or ["ANY"])}
        new_routes = {(m, normalize_route(r["path"])): r for r in nf.get("routes", []) for m in (r.get("methods") or ["ANY"])}
        if of or f.get("status") == "deleted":
            for key in sorted(set(old_routes) - set(new_routes)):
                add("route", "%s %s" % key, support, "breaking", "route removed or its path/method changed", [],
                    {"file": old_path})
        if of:
            for key in sorted(set(new_routes) - set(old_routes)):
                add("route", "%s %s" % key, support, "compatible", "route added", [], {"file": path})
        old_env = {e["name"] for e in of.get("env", [])}
        for e in nf.get("env", []):
            if e["name"] in old_env or (not of and f.get("status") not in ("added", "proposed_edit")):
                continue
            if e.get("required"):
                add("env_var", e["name"], support, "potentially_breaking",
                    "newly required environment variable; every deployment must provide it",
                    [report.add_evidence("env_read", path, e.get("line"), {"reason": "new_env_read", "node": e["name"]})])
            else:
                add("env_var", e["name"], support, "informational", "new optional environment variable read",
                    [report.add_evidence("env_read", path, e.get("line"), {"reason": "new_env_read", "node": e["name"]})])

    for o in cs.other:
        ev = list(o.get("evidence") or [])
        kind, change, key = o["kind"], o["change"], o.get("key") or ""
        if kind == "config_key":
            compat = {"removed": "breaking", "added": "compatible"}.get(change)
            if change == "value_changed":
                compat = "potentially_breaking" if o.get("type_changed") else "informational"
            if compat:
                add("config_key", "%s#%s" % (o.get("path"), key), "supported", compat, "configuration key %s" % change.replace("_", " "), ev)
        elif kind == "env_var":
            add("env_var", key, "supported", "potentially_breaking" if change == "removed" else "informational",
                "environment variable %s the template" % ("removed from" if change == "removed" else "added to"), ev)
        elif kind == "db_entity":
            subject = "table " + key
            if change in ("drop_table", "removed", "truncate"):
                add("db_schema", subject, "heuristic", "breaking", "table %s" % change.replace("_", " "), ev)
            elif change in ("create_table", "added"):
                add("db_schema", subject, "heuristic", "compatible", "table created", ev)
            for c in o.get("changes") or []:
                action = c.get("action")
                if action in ("drop_column", "rename_column", "rename_table"):
                    compat = "breaking"
                elif action == "alter_column":
                    compat = "potentially_breaking"
                elif action == "add_column":
                    compat = "breaking" if c.get("not_null") and not c.get("default") else "compatible"
                elif action in ("drop_constraint", "add_constraint"):
                    compat = "potentially_breaking"
                else:
                    compat = "informational"
                desc = "%s %s" % (action.replace("_", " "), c.get("column") or "")
                if action == "add_column" and compat == "breaking":
                    desc += " (NOT NULL without default fails for existing rows and old inserts)"
                add("db_schema", subject, "heuristic", compat, desc.strip(), ev)
            if o.get("old_fields") is not None:
                for compat, desc in _field_items(
                        [{"name": x["name"], "optional": x["optional"] or x.get("default"), "type": x["type"]} for x in o["old_fields"]],
                        [{"name": x["name"], "optional": x["optional"] or x.get("default"), "type": x["type"]} for x in o["new_fields"]],
                        "prisma"):
                    add("db_schema", subject, "heuristic", compat, desc, ev)
        elif kind == "external_package":
            if change == "removed":
                add("dependency", key, "supported", "potentially_breaking", "dependency removed from %s" % o.get("path"), ev)
            elif change == "version_changed":
                a, b = _major(o.get("old_spec")), _major(o.get("new_spec"))
                compat = "potentially_breaking" if a is not None and b is not None and a != b else "informational"
                add("dependency", key, "supported", compat, "version %s -> %s" % (o.get("old_spec"), o.get("new_spec")), ev)
        elif kind == "package_manifest":
            add("package_manifest", "%s %s" % (o.get("path"), key), "supported", "potentially_breaking",
                "package %s changed; consumers resolve the package through it" % key, ev)
    order = {"breaking": 0, "potentially_breaking": 1, "compatible": 2, "informational": 3}
    out.sort(key=lambda c: (order[c["compatibility"]], c["category"], c["subject"], c["description"]))
    seen, unique = set(), []
    for c in out:
        if c["id"] not in seen:
            seen.add(c["id"])
            unique.append(c)
    return unique
