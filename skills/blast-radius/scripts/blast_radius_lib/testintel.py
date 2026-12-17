"""Test intelligence: associated tests, tests that may need updating, critical paths with no
discoverable test, advisory targeted commands (never executed) and missing validation
scenarios. A test that references a file is evidence of a link, not of adequacy."""

from __future__ import annotations

import posixpath
import re
from collections import deque

from .graph import file_id
from .impact import classify
from .util import any_glob

_SAFE_ARG = re.compile(r"^[A-Za-z0-9_./@+\-:]+$")
_AUTH_WORDS = re.compile(r"(?i)(auth|login|logout|session|token|password|passwd|permission|acl|rbac|oauth|jwt|crypto|"
                         r"secret|credential|sso|saml|csrf|cors|signup|signin|privilege|admin)")


def is_auth_sensitive(node):
    if node["attrs"].get("auth"):
        return True
    name = node.get("name") or ""
    path = node.get("path") or ""
    return bool(_AUTH_WORDS.search(name) or _AUTH_WORDS.search(path))


def _nearest_runner(path, facts):
    d = posixpath.dirname(path)
    while True:
        pj = (d + "/package.json") if d else "package.json"
        f = facts.get(pj)
        if f and f.get("lang") == "package_json":
            return f.get("package", {}).get("test_runner")
        if not d:
            return None
        d = posixpath.dirname(d)


def _uses_pytest(facts, records):
    if any(r.split("/")[-1] in ("conftest.py", "pytest.ini") for r in records):
        return True
    for rel, f in facts.items():
        if f.get("lang") == "pyproject" and f.get("pytest_configured"):
            return True
        if f.get("lang") in ("requirements", "pyproject"):
            if any(d["name"] == "pytest" for d in f.get("deps", [])):
                return True
    return False


def _tests_reaching(graph, start, max_depth=6, max_nodes=3000):
    """Test nodes (or test files) that depend on ``start`` within a bounded reverse walk."""
    found = []
    seen = {start}
    q = deque([(start, 0)])
    while q and len(seen) < max_nodes:
        v, d = q.popleft()
        if d >= max_depth:
            continue
        for idx in graph.inc.get(v, ()):
            e = graph.edges[idx]
            if e["kind"] == "defines":
                continue
            u = e["src"]
            if u in seen:
                continue
            un = graph.nodes.get(u, {})
            is_test = un.get("kind") == "test" or (un.get("kind") == "file" and un.get("attrs", {}).get("test"))
            if e["certainty"] == "inferred" and not is_test:
                continue
            seen.add(u)
            if is_test:
                found.append(u)
                continue
            q.append((u, d + 1))
        node = graph.nodes.get(v, {})
        if node.get("kind") in ("symbol", "test") and node.get("path") and node["attrs"].get("parent") is None:
            fid = file_id(node["path"])
            for idx in graph.inc.get(fid, ()):
                e = graph.edges[idx]
                if e["kind"] in ("imports", "tests") and e["src"] not in seen:
                    un = graph.nodes.get(e["src"], {})
                    if un.get("attrs", {}).get("test"):
                        seen.add(e["src"])
                        found.append(e["src"])
    return found


def analyze_tests(graph, trav, changeset, facts, records, critical_globs, report):
    state = trav.state
    seeds = {s.node: s for s in changeset.seeds}
    associated = {}
    for nid, st in state.items():
        node = graph.nodes.get(nid)
        if node is None:
            continue
        is_test_file = node["kind"] == "file" and node["attrs"].get("test")
        if node["kind"] != "test" and not is_test_file:
            continue
        via = trav.path_to(nid)
        certainty = "observed"
        for idx, _n, _c in via:
            if idx is not None and graph.edges[idx]["certainty"] == "inferred":
                certainty = "inferred"
        evidence = [report.edge_evidence(graph, idx) for idx, _n, _c in via if idx is not None][:4]
        associated[nid] = {"node": nid, "path": node.get("path"), "name": node["name"], "kind": node["kind"],
                           "class": classify(st), "depth": st["depth"], "link": certainty,
                           "changed": bool(st.get("seed")), "mode": st["mode"], "evidence": evidence,
                           "cases": node["attrs"].get("cases")}
    may_update = []
    for nid, item in sorted(associated.items()):
        st = state[nid]
        reasons = []
        if st["mode"] == "broken":
            reasons.append("depends on something that was removed or renamed")
        cur = st
        hops = 0
        while cur is not None and not cur.get("seed") and hops < 3:
            prev = cur.get("prev")
            if prev in seeds and seeds[prev].reason in ("signature_changed", "signature_change_proposed"):
                if hops == 0:
                    reasons.append("references %s whose signature changed" % graph.nodes[prev]["name"])
                else:
                    reasons.append("reaches %s transitively (%d hops); its signature changed" % (graph.nodes[prev]["name"],
                                                                                                hops + 1))
                break
            cur = state.get(prev) if prev else None
            hops += 1
        if reasons:
            may_update.append({"node": nid, "path": item["path"], "name": item["name"], "reasons": reasons,
                               "evidence": item["evidence"]})
    # critical candidates
    candidates = []
    for nid, st in state.items():
        node = graph.nodes.get(nid)
        if node is None or node["kind"] not in ("symbol", "route") or node["attrs"].get("ghost"):
            continue
        if node.get("path") and graph.nodes.get(file_id(node["path"]), {}).get("attrs", {}).get("test"):
            continue
        why = []
        if node["kind"] == "route":
            why.append("HTTP route")
        if node["attrs"].get("exported") and node["attrs"].get("parent") is None and st.get("seed"):
            why.append("changed public symbol")
        if node["kind"] == "symbol" and is_auth_sensitive(node):
            why.append("authentication or authorization related")
        if critical_globs and node.get("path") and any_glob(node["path"], critical_globs):
            why.append("matches --critical")
        if why:
            candidates.append((nid, why))
    candidates.sort(key=lambda x: (-len(x[1]), x[0]))
    untested = []
    covered = []
    for nid, why in candidates[:200]:
        tests = _tests_reaching(graph, nid)
        node = graph.nodes[nid]
        if tests:
            covered.append({"node": nid, "tests": sorted(set(tests))[:10]})
        else:
            untested.append({"node": nid, "path": node.get("path"), "name": node["name"], "why": why,
                             "class": classify(state[nid])})
    commands = suggest_commands(associated, facts, records, changeset)
    scenarios = missing_scenarios(graph, changeset, state, trav)
    return {
        "associated": sorted(associated.values(), key=lambda x: (x["depth"], x["path"] or "", x["name"])),
        "may_need_updating": may_update,
        "untested_critical": untested,
        "critical_with_tests": covered,
        "suggested_commands": commands,
        "missing_scenarios": scenarios,
        "adequacy_note": "A linked test shows a static relationship only; it does not show the test exercises the changed "
                         "behaviour or asserts the right outcome.",
    }


def suggest_commands(associated, facts, records, changeset):
    py_ids, js_files, omitted = [], {}, []
    for item in associated.values():
        path = item["path"] or ""
        if not path:
            continue
        if not _SAFE_ARG.match(path):
            omitted.append(path)
            continue
        if path.endswith(".py"):
            if item["kind"] == "test" and re.fullmatch(r"[A-Za-z_][\w.]*", item["name"] or ""):
                py_ids.append(path + "::" + item["name"].replace(".", "::"))
            else:
                py_ids.append(path)
        elif re.search(r"\.[cm]?[jt]sx?$", path):
            runner = _nearest_runner(path, facts)
            js_files.setdefault(runner, set()).add(path)
    out = []
    if py_ids:
        files_only = sorted({p.split("::")[0] for p in py_ids})
        ids = sorted(set(py_ids))
        reduced = [i for i in ids if "::" not in i or i.split("::")[0] not in ids]
        if _uses_pytest(facts, records):
            out.append({"runner": "pytest", "command": "python -m pytest " + " ".join(reduced[:40]),
                        "scope": "%d test targets" % len(reduced), "executed": False})
        else:
            mods = [p[:-3].replace("/", ".") for p in files_only if re.fullmatch(r"[\w/]+\.py", p)]
            if mods:
                out.append({"runner": "unittest", "command": "python -m unittest " + " ".join(mods[:40]),
                            "scope": "%d test modules" % len(mods), "executed": False})
    for runner, files in sorted(js_files.items(), key=lambda x: str(x[0])):
        fl = sorted(files)[:40]
        if runner == "vitest":
            cmd = "npx vitest run " + " ".join(fl)
        elif runner == "jest":
            cmd = "npx jest " + " ".join(fl)
        elif runner == "mocha":
            cmd = "npx mocha " + " ".join(fl)
        else:
            cmd = "<your test runner> " + " ".join(fl)
        out.append({"runner": runner or "unknown", "command": cmd, "scope": "%d test files" % len(fl), "executed": False})
    changed_js = sorted(f["path"] for f in changeset.files if f.get("path") and re.search(r"\.[cm]?[jt]sx?$", f["path"])
                        and _SAFE_ARG.match(f["path"]))
    if changed_js and any(r == "jest" for r in js_files):
        out.append({"runner": "jest", "command": "npx jest --findRelatedTests " + " ".join(changed_js[:40]),
                    "scope": "jest's own related-test search (cross-check)", "executed": False})
    if omitted:
        out.append({"runner": None, "command": None, "scope": "omitted %d paths containing shell-sensitive characters" % len(omitted),
                    "executed": False, "omitted_paths": sorted(omitted)[:20]})
    return out


def missing_scenarios(graph, changeset, state, trav):
    out = []

    def add(key, text, basis):
        if not any(o["id"] == key for o in out):
            out.append({"id": key, "text": text, "basis": basis, "advisory": True})
    reasons = {s.reason for s in changeset.seeds}
    if "signature_changed" in reasons or "signature_change_proposed" in reasons:
        add("call_sites_old_signature", "Exercise every listed caller with the new signature, including keyword and "
            "default-argument call forms.", "a function signature changed")
    if {"removed", "file_deleted", "file_renamed_from", "removal_proposed"} & reasons:
        add("removed_reference_paths", "Import and load every dependent module (including lazily or dynamically loaded "
            "ones) to confirm nothing still refers to the removed or renamed code.", "code was removed or renamed")
    if any(r.startswith("ddl_") or r.startswith("prisma_model") for r in reasons):
        add("migration_roundtrip", "Apply the migration to a copy of realistic data, then run the previous release's "
            "code against the new schema (and roll back if supported).", "database schema changed")
    if any(r.startswith("config_") for r in reasons):
        add("config_old_new", "Start the application with the old configuration file and with the new one; check "
            "defaults for keys that were added, removed or retyped.", "configuration keys changed")
    if any(r.startswith("env_var") for r in reasons):
        add("env_missing", "Start the service with the environment variable unset and with it set, in each deployment "
            "environment.", "environment variable template changed")
    if any(r.startswith("dependency_") for r in reasons):
        add("dependency_upgrade", "Run the importing modules' tests against the new dependency version and review its "
            "changelog for breaking changes; confirm lockfiles were regenerated.", "a dependency manifest changed")
    if any(graph.nodes.get(n, {}).get("kind") == "route" for n in state):
        add("route_contract", "Call each affected HTTP route with the request shapes existing clients send (including "
            "error and unauthenticated cases).", "an HTTP route is in the impact set")
    if any(s.reason == "module_level_code_changed" for s in changeset.seeds):
        add("import_side_effects", "Import the changed module in a fresh process and check start-up side effects "
            "(registration, configuration, global state).", "module-level code changed")
    for nid, st in state.items():
        node = graph.nodes.get(nid)
        if node and node["kind"] == "symbol" and st.get("seed") and is_auth_sensitive(node):
            add("auth_negative", "Test unauthenticated, expired-credential and insufficient-permission requests against "
                "the changed authentication or authorization code.", "authentication-related code changed")
            break
    if any(st["phase"] == 2 for st in state.values()):
        add("runtime_paths", "Run an integration test that exercises the runtime-only links (environment, "
            "configuration, database, HTTP or dynamic imports) listed under potential runtime impact.",
            "impact reaches nodes only through inferred or runtime edges")
    return out
