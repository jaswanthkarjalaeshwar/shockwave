"""Builds the typed dependency graph from per-file facts.

Resolution: Python module maps for the repository root, ``src/`` layouts and every
directory holding pyproject.toml/setup.py/setup.cfg (namespace packages included), the
importing file's own folder when it is not a package, packages elsewhere in the repository
matched by name (inferred; ambiguous names are reported), path-based relative imports; JS/TS relative specifiers with extension and index probing, TS
ESM ``.js`` to ``.ts`` mapping, tsconfig/jsconfig ``baseUrl``/``paths`` with ``extends``
chains, and npm/yarn/pnpm workspace packages. Names are bound through import aliases and
re-export chains (barrels, ``__init__`` re-exports, ``export * from``). Everything that
cannot be resolved is recorded, never guessed silently.
"""

from __future__ import annotations

import posixpath
import re
import sys
from collections import defaultdict

from .graph import (Graph, art_id, cfg_id, db_id, env_id, ext_id, file_id, mod_id, normalize_route, route_id,
                    sym_id, test_id)
from .adapters.generic import normalize_pypi
from .util import glob_match

MODULE = "<module>"
_STDLIB = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}
_NODE_BUILTINS = {
    "assert", "async_hooks", "buffer", "child_process", "cluster", "console", "constants", "crypto", "dgram",
    "diagnostics_channel", "dns", "domain", "events", "fs", "http", "http2", "https", "inspector", "module", "net",
    "os", "path", "perf_hooks", "process", "punycode", "querystring", "readline", "repl", "stream",
    "string_decoder", "sys", "timers", "tls", "trace_events", "tty", "url", "util", "v8", "vm", "wasi",
    "worker_threads", "zlib", "test", "sqlite",
}
_PY_DIST = {
    "yaml": "pyyaml", "sklearn": "scikit-learn", "PIL": "pillow", "cv2": "opencv-python", "bs4": "beautifulsoup4",
    "dateutil": "python-dateutil", "jwt": "pyjwt", "dotenv": "python-dotenv", "attr": "attrs",
    "Crypto": "pycryptodome", "OpenSSL": "pyopenssl", "MySQLdb": "mysqlclient", "serial": "pyserial",
    "usb": "pyusb", "magic": "python-magic", "google.protobuf": "protobuf", "gi": "pygobject",
    "win32api": "pywin32", "pkg_resources": "setuptools", "jose": "python-jose", "slugify": "python-slugify",
    "multipart": "python-multipart", "docx": "python-docx", "pptx": "python-pptx", "fitz": "pymupdf",
    "skimage": "scikit-image", "zmq": "pyzmq", "nacl": "pynacl", "socks": "pysocks", "ldap": "python-ldap",
    "kafka": "kafka-python", "telegram": "python-telegram-bot", "github": "pygithub", "git": "gitpython",
}
_JS_EXTS = (".ts", ".tsx", ".mts", ".cts", ".d.ts", ".js", ".jsx", ".mjs", ".cjs", ".json")
_TS_FOR_JS = {".js": (".ts", ".tsx"), ".jsx": (".tsx",), ".mjs": (".mts",), ".cjs": (".cts",)}


def py_dist(dotted: str) -> str:
    parts = dotted.split(".")
    two = ".".join(parts[:2])
    if two in _PY_DIST:
        return _PY_DIST[two]
    return normalize_pypi(_PY_DIST.get(parts[0], parts[0]))


def js_package_name(spec: str) -> str:
    parts = spec.split("/")
    if spec.startswith("@") and len(parts) > 1:
        return parts[0] + "/" + parts[1]
    return parts[0]


def _norm(path: str) -> str:
    p = posixpath.normpath(path) if path else ""
    return "" if p == "." else p


# =============================================================================== Python resolver

class PyResolver:
    def __init__(self, files, project_dirs):
        roots = {""}
        for d in project_dirs:
            roots.add(d)
        for r in list(roots):
            roots.add(r + "/src" if r else "src")
        self.roots = sorted(roots, key=len, reverse=True)
        self.files = files
        self.mods = defaultdict(list)
        self.ns = defaultdict(set)
        self.file_mod = {}
        for p in sorted(files):
            if not p.endswith((".py", ".pyi")):
                continue
            for r in self.roots:
                if r and not p.startswith(r + "/"):
                    continue
                sub = p[len(r) + 1:] if r else p
                stem = sub[:-3] if sub.endswith(".py") else sub[:-4]
                parts = stem.split("/")
                is_pkg = parts[-1] == "__init__"
                if is_pkg:
                    parts = parts[:-1]
                if not parts or not all(x.isidentifier() for x in parts):
                    continue
                dotted = ".".join(parts)
                self.mods[dotted].append((r, p, is_pkg))
                for k in range(1, len(parts)):
                    self.ns[".".join(parts[:k])].add((r + "/" if r else "") + "/".join(parts[:k]))
                if p not in self.file_mod:
                    self.file_mod[p] = (r, dotted, is_pkg)
        self.top_internal = {d.split(".")[0] for d in self.mods} | {d.split(".")[0] for d in self.ns}
        # Topmost packages by name: any folder with __init__.py whose parent folder is not itself a package.
        self.pkg_homes = defaultdict(list)
        for p in sorted(files):
            if p.endswith("/__init__.py"):
                pkg = posixpath.dirname(p)
                home = posixpath.dirname(pkg)
                if (home + "/__init__.py" if home else "__init__.py") not in files:
                    self.pkg_homes[posixpath.basename(pkg)].append(home)
        self._outside_memo = {}

    def resolve(self, dotted, from_file):
        """Return a module key: a file path, or 'dir/' for a namespace package, or None."""
        key = self._resolve_known(dotted, from_file)
        return key if key is not None else self.outside_roots(dotted, from_file)[0]

    def certainty(self, dotted, from_file, default):
        """A link that needed a package-name match is inferred, whatever the import statement itself says."""
        if self._resolve_known(dotted, from_file) is not None:
            return default
        return "inferred" if self.outside_roots(dotted, from_file)[1] == "package_name" else default

    def outside_roots(self, dotted, from_file):
        """Resolve an absolute import that no known root explains. Returns (key, how, candidate homes).

        ``script_folder``: Python puts a script's own folder first on the path, so a neighbour of a file that is
        not in a package resolves exactly. ``package_name``: exactly one nearest package in the repository has this
        name; some path setting must make it importable. ``ambiguous``: several equally near packages do.
        """
        top = dotted.split(".")[0] if dotted else ""
        if not top or top in _STDLIB:
            return None, None, []
        folder = posixpath.dirname(from_file)
        memo = (dotted, folder)
        if memo not in self._outside_memo:
            self._outside_memo[memo] = self._find_outside(dotted, top, folder)
        return self._outside_memo[memo]

    def _find_outside(self, dotted, top, folder):
        rest = dotted.replace(".", "/")
        prefix = folder + "/" if folder else ""
        if prefix + "__init__.py" not in self.files:
            own = prefix + top
            if own + ".py" in self.files or own + "/__init__.py" in self.files:
                return self.probe_path(prefix + rest), "script_folder", []
        homes = self.pkg_homes.get(top) or []
        if not homes:
            return None, None, []
        here = folder.split("/") if folder else []

        def shared(home):
            n = 0
            for a, b in zip(here, home.split("/") if home else []):
                if a != b:
                    break
                n += 1
            return n
        best = max(shared(h) for h in homes)
        near = [h for h in homes if shared(h) == best]
        if len(near) > 1:
            return None, "ambiguous", near
        return self.probe_path((near[0] + "/" if near[0] else "") + rest), "package_name", near

    def _resolve_known(self, dotted, from_file):
        cands = self.mods.get(dotted)
        if cands:
            if len(cands) == 1:
                return cands[0][1]

            def score(c):
                r, p, is_pkg = c
                contains = 1 if (r == "" or from_file.startswith(r + "/")) else 0
                return (contains, len(r), 1 if p.endswith(".py") else 0, 1 if is_pkg else 0, -len(p), p)
            return max(cands, key=score)[1]
        dirs = self.ns.get(dotted)
        if dirs:
            best = sorted(dirs, key=lambda d: (0 if from_file.startswith(d.split("/")[0]) else 1, -len(d), d))[0]
            return best + "/"
        return None

    def probe_path(self, base):
        for cand in (base + ".py", base + "/__init__.py", base + ".pyi", base + "/__init__.pyi"):
            if cand in self.files:
                return cand
        if any(f.startswith(base + "/") and f.endswith(".py") for f in self._dir_index().get(base, ())):
            return base + "/"
        return None

    def _dir_index(self):
        idx = getattr(self, "_didx", None)
        if idx is None:
            idx = defaultdict(list)
            for f in self.files:
                if f.endswith((".py", ".pyi")):
                    idx[posixpath.dirname(f)].append(f)
            self._didx = idx
        return idx

    def relative_base(self, rel, level):
        base = posixpath.dirname(rel)
        for _ in range(level - 1):
            if not base:
                return None
            base = posixpath.dirname(base)
        return base

    def submodule(self, key, name):
        if key is None:
            return None
        if key.endswith("/"):
            base = key[:-1]
        elif key.endswith(("/__init__.py", "/__init__.pyi")):
            base = posixpath.dirname(key)
        elif key in ("__init__.py", "__init__.pyi"):
            base = ""
        else:
            return None
        return self.probe_path((base + "/" + name) if base else name)

    def dotted_of(self, path):
        m = self.file_mod.get(path)
        return m[1] if m else None


# =============================================================================== JS resolver

class JsResolver:
    def __init__(self, files, facts):
        self.files = files
        self.facts = facts
        self.ts_cache = {}
        self.memo = {}
        self.notes = set()
        self.local_pkgs = {}
        self.workspace_globs = []
        for rel in sorted(facts):
            f = facts[rel]
            if f.get("lang") == "package_json":
                pkg = f.get("package", {})
                if posixpath.dirname(rel) == "" and pkg.get("workspaces"):
                    self.workspace_globs.extend(pkg["workspaces"])
                name = pkg.get("name")
                if name and posixpath.dirname(rel) != "":
                    self.local_pkgs.setdefault(name, posixpath.dirname(rel))
            elif f.get("lang") == "pnpm_workspace":
                self.workspace_globs.extend(f.get("package", {}).get("workspaces", []))
        self.pkg_json = {posixpath.dirname(r): r for r, f in facts.items() if f.get("lang") == "package_json"}

    def in_workspace(self, d):
        return any(glob_match(d, g.rstrip("/")) for g in self.workspace_globs if not g.startswith("!"))

    def probe(self, base):
        base = _norm(base)
        if base in self.files and not base.endswith("/"):
            return base
        root, ext = posixpath.splitext(base)
        for alt in _TS_FOR_JS.get(ext, ()):
            if root + alt in self.files:
                return root + alt
        for e in _JS_EXTS:
            if base + e in self.files:
                return base + e
        for e in _JS_EXTS:
            cand = (base + "/index" + e) if base else ("index" + e)
            if cand in self.files:
                return cand
        pj = (base + "/package.json") if base else "package.json"
        if pj in self.files and pj in self.facts:
            pkg = self.facts[pj].get("package", {})
            for key in ("types", "module", "main"):
                entry = pkg.get(key)
                if isinstance(entry, str):
                    hit = self._entry(base, entry)
                    if hit:
                        return hit
        return None

    def _entry(self, pkg_dir, entry):
        cand = _norm(posixpath.join(pkg_dir, entry))
        hit = self.probe_file_only(cand)
        if hit:
            return hit
        m = re.match(r"^(?:\./)?(dist|build|lib|out)/(.*?)(\.d)?\.[cm]?[jt]sx?$", entry)
        if m:
            src = _norm(posixpath.join(pkg_dir, "src", m.group(2)))
            return self.probe_file_only(src)
        return None

    def probe_file_only(self, base):
        if base in self.files:
            return base
        root, ext = posixpath.splitext(base)
        for alt in _TS_FOR_JS.get(ext, ()):
            if root + alt in self.files:
                return root + alt
        for e in _JS_EXTS:
            if base + e in self.files:
                return base + e
        for e in _JS_EXTS:
            if base + "/index" + e in self.files:
                return base + "/index" + e
        return None

    def tsconfig_for(self, from_file):
        d = posixpath.dirname(from_file)
        chain = []
        cur = d
        while True:
            if cur in self.ts_cache:
                cfg = self.ts_cache[cur]
                break
            found = None
            for name in ("tsconfig.json", "jsconfig.json"):
                cand = (cur + "/" + name) if cur else name
                if cand in self.facts and self.facts[cand].get("lang") == "tsconfig":
                    found = cand
                    break
            if found:
                cfg = self._load_ts(found, 0)
                self.ts_cache[cur] = cfg
                break
            chain.append(cur)
            if not cur:
                cfg = {}
                break
            cur = posixpath.dirname(cur)
        for c in chain:
            self.ts_cache[c] = cfg
        return cfg

    def _load_ts(self, rel, depth):
        f = self.facts.get(rel)
        if not f or f.get("lang") != "tsconfig" or depth > 6:
            return {}
        cfg = f.get("tsconfig", {})
        d = posixpath.dirname(rel)
        merged = {}
        for ext in cfg.get("extends", []):
            if ext.startswith("."):
                p = _norm(posixpath.join(d, ext))
                if not p.endswith(".json") and p + ".json" in self.facts:
                    p += ".json"
                merged.update(self._load_ts(p, depth + 1))
            else:
                self.notes.add("tsconfig extends a package config (%s) that is not read" % ext[:80])
        if cfg.get("baseUrl") is not None:
            merged["baseUrl"] = _norm(posixpath.join(d, cfg["baseUrl"]))
        if cfg.get("paths") is not None:
            merged["paths"] = cfg["paths"]
            merged["paths_dir"] = d
        merged["config"] = rel
        return merged

    def resolve(self, spec, from_file):
        key = (spec, posixpath.dirname(from_file))
        hit = self.memo.get(key)
        if hit is None:
            hit = self._resolve(spec, from_file)
            self.memo[key] = hit
        return hit

    def _resolve(self, spec, from_file):
        if not spec:
            return ("unresolved", "empty specifier", None)
        if spec.startswith("./") or spec.startswith("../") or spec in (".", ".."):
            base = posixpath.normpath(posixpath.join(posixpath.dirname(from_file), spec))
            if base == ".." or base.startswith("../"):
                return ("unresolved", "resolves outside the repository", None)
            hit = self.probe("" if base == "." else base)
            return ("file", hit, "relative") if hit else ("unresolved", "relative path not found", None)
        if spec.startswith("/") or re.match(r"^[a-zA-Z]+:", spec) and not spec.startswith("node:"):
            if re.match(r"^https?://", spec):
                return ("ext", ext_id("url", spec[:200]), "url")
            return ("unresolved", "absolute or scheme specifier", None)
        name = spec[5:] if spec.startswith("node:") else spec
        if spec.startswith("node:") or name.split("/")[0] in _NODE_BUILTINS:
            return ("ext", ext_id("node", name.split("/")[0]), "node_builtin")
        cfg = self.tsconfig_for(from_file)
        paths = cfg.get("paths")
        if paths:
            base_dir = cfg.get("baseUrl") if cfg.get("baseUrl") is not None else cfg.get("paths_dir", "")
            best, best_score, star = None, -1, ""
            for pattern, targets in paths.items():
                if "*" in pattern:
                    pre, suf = pattern.split("*", 1)
                    if spec.startswith(pre) and spec.endswith(suf) and len(spec) >= len(pre) + len(suf):
                        if len(pre) > best_score:
                            best, best_score, star = targets, len(pre), spec[len(pre):len(spec) - len(suf)]
                elif pattern == spec:
                    best, best_score, star = targets, 10 ** 6, ""
            if best is not None:
                for t in best:
                    hit = self.probe(posixpath.join(base_dir, t.replace("*", star)))
                    if hit:
                        return ("file", hit, "tsconfig_paths")
        pkg = js_package_name(spec)
        if pkg in self.local_pkgs:
            pdir = self.local_pkgs[pkg]
            sub = spec[len(pkg):].lstrip("/")
            hit = self._local_package(pdir, sub)
            rule = "workspace_package" if self.in_workspace(pdir) else "local_package"
            if hit:
                return ("file", hit, rule)
            return ("unresolved", "local package %s entry not found" % pkg, None)
        if cfg.get("baseUrl") is not None:
            hit = self.probe_file_only(_norm(posixpath.join(cfg["baseUrl"], spec)))
            if hit:
                return ("file", hit, "tsconfig_baseurl")
        return ("ext", ext_id("npm", pkg), "npm_package")

    def _local_package(self, pdir, sub):
        pj = pdir + "/package.json"
        pkg = self.facts.get(pj, {}).get("package", {})
        exports = pkg.get("exports")
        if sub:
            if isinstance(exports, dict):
                target = exports.get("./" + sub)
                target = _first_export_string(target)
                if target:
                    hit = self._entry(pdir, target)
                    if hit:
                        return hit
            return self.probe_file_only(_norm(pdir + "/" + sub)) or self.probe_file_only(_norm(pdir + "/src/" + sub))
        candidates = []
        if isinstance(exports, str):
            candidates.append(exports)
        elif isinstance(exports, dict):
            dot = exports.get(".", exports if not any(k.startswith(".") for k in exports) else None)
            t = _first_export_string(dot)
            if t:
                candidates.append(t)
        for key in ("types", "module", "main"):
            if isinstance(pkg.get(key), str):
                candidates.append(pkg[key])
        for c in candidates:
            hit = self._entry(pdir, c)
            if hit:
                return hit
        return self.probe_file_only(pdir + "/src/index") or self.probe_file_only(pdir + "/index")


def _first_export_string(value, depth=0):
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and depth < 4:
        for key in ("types", "import", "module", "require", "node", "default"):
            if key in value:
                hit = _first_export_string(value[key], depth + 1)
                if hit:
                    return hit
        for v in value.values():
            hit = _first_export_string(v, depth + 1)
            if hit:
                return hit
    return None


# =============================================================================== linker

class Linker:
    def __init__(self, index):
        self.index = index
        self.facts = index.facts
        self.files = set(index.records)
        self.g = Graph()
        self.unresolved = []
        self.uncertain = []
        self.notes = []
        project_dirs = sorted({posixpath.dirname(r) for r in self.files
                               if r.split("/")[-1] in ("pyproject.toml", "setup.py", "setup.cfg") and posixpath.dirname(r)})
        self.py = PyResolver(self.files, project_dirs)
        self.js = JsResolver(self.files, self.facts)
        self.bind = defaultdict(lambda: defaultdict(dict))
        self.stars = defaultdict(lambda: defaultdict(list))
        self.top_syms = defaultdict(dict)
        self.all_syms = defaultdict(dict)
        self.scope_node = {}
        self.matched_by_name = defaultdict(set)
        self._py_memo = {}
        self._js_memo = {}

    # ------------------------------------------------------------------ build
    def build(self):
        for rel in sorted(self.index.records):
            rec = self.index.records[rel]
            f = self.facts.get(rel)
            self.g.add_node(file_id(rel), "file", rel.split("/")[-1], rel,
                            status=rec.get("status"), excluded=rec.get("reason"),
                            lang=(f or {}).get("lang"), test=bool((f or {}).get("is_test")) or None,
                            parse_error=(f or {}).get("parse", {}).get("error") if f and not f.get("parse", {}).get("ok", True) else None)
        for rel in sorted(self.facts):
            self._symbols(rel, self.facts[rel])
        for rel in sorted(self.facts):
            f = self.facts[rel]
            if f.get("lang") == "python":
                self._py_imports(rel, f)
                for init in self._init_chain(rel):
                    self.g.add_edge(file_id(rel), file_id(init), "imports", "observed", "python", "package_init_self",
                                    rel, None, names=[])
            elif f.get("lang") in ("js", "ts"):
                self._js_imports(rel, f)
        for rel in sorted(self.facts):
            f = self.facts[rel]
            if f.get("lang") in ("python", "js", "ts"):
                self._references(rel, f)
                for d in f.get("dynamic", []):
                    self.uncertain.append({"path": rel, "line": d["line"], "scope": d["scope"], "kind": d["kind"],
                                           "detail": d["detail"]})
        self._label_matched_by_name()
        self._runtime_edges()
        self._manifests()
        self._test_conventions()
        return self.g

    # ------------------------------------------------------------------ symbols
    def _symbols(self, rel, f):
        lang = f.get("lang")
        if lang not in ("python", "js", "ts"):
            return
        test_scopes = {t["scope"] for t in f.get("tests", [])}
        cases = defaultdict(list)
        for t in f.get("tests", []):
            cases[t["scope"]].append(t["name"])
        adapter = "python" if lang == "python" else "js"
        for s in f.get("symbols", []):
            name = s["name"]
            is_test = s["kind"] == "test_block" or (name in test_scopes and lang == "python")
            nid = test_id(rel, name) if is_test else sym_id(rel, name)
            attrs = {
                "symbol_kind": s["kind"], "exported": s.get("exported"), "parent": s.get("parent"),
                "sig": s.get("sig"), "params": s.get("params"), "fields": s.get("fields") or None,
                "auth": s.get("auth"), "table": s.get("table"), "orm": s.get("orm"), "hash": s.get("hash"),
                "decorators": s.get("decorators") or None, "methods": s.get("methods") or None,
                "tags": s.get("tags") or None, "approximate": s.get("approximate"),
                "cases": cases.get(name) if is_test and lang != "python" else None,
            }
            self.g.add_node(nid, "test" if is_test else "symbol", name, rel, s["start"], s["end"], **attrs)
            parent = s.get("parent")
            pid = sym_id(rel, parent) if parent else file_id(rel)
            self.g.add_edge(pid, nid, "defines", "observed", adapter, "member" if parent else "definition", rel, s["start"])
            self.scope_node[(rel, name)] = nid
            self.all_syms[rel][name] = nid
            if not parent and s["kind"] != "test_block":
                self.top_syms[rel].setdefault(name, nid)

    # ------------------------------------------------------------------ python imports
    def _py_imports(self, rel, f):
        src = file_id(rel)
        for imp in f.get("imports", []):
            scope = imp.get("scope") or MODULE
            line = imp.get("line")
            certainty = "inferred" if imp.get("dynamic") or imp.get("fallback") else "observed"
            flags = {"type_only": imp.get("type_only") or None, "conditional": imp.get("conditional") or None}
            kind = imp["kind"]
            level = imp.get("level") or 0
            module = imp.get("module") or ""
            if level == 0 and module:
                certainty = self.py.certainty(module, rel, certainty)
                _, how, homes = self.py.outside_roots(module, rel)
                if how == "package_name" and certainty == "inferred":
                    self.matched_by_name[rel].add(_norm(posixpath.join(homes[0], module.split(".")[0])) + "/")
            if kind in ("import", "dynamic") and level == 0:
                key = self.py.resolve(module, rel)
                rule = "importlib_literal" if kind == "dynamic" else "import"
                if key:
                    self._py_edge(src, key, ["*"], certainty, rule, rel, line, flags)
                    self._py_parent_inits(src, module, rel, line, flags)
                    if kind == "import":
                        if imp.get("alias"):
                            self.bind[rel][scope][imp["bind"]] = ("pymod", key)
                        else:
                            top = module.split(".")[0]
                            self.bind[rel][scope][imp["bind"]] = ("pymod", self.py.resolve(top, rel) or key)
                else:
                    target = self._py_missing(rel, module, line, scope, certainty)
                    if target:
                        self.g.add_edge(src, target, "imports", certainty, "python", rule, rel, line, names=["*"], **flags)
                        if kind == "import":
                            self.bind[rel][scope][imp["bind"]] = ("ext", target)
                continue
            if kind == "dynamic":
                base = self.py.relative_base(rel, level)
                key = self.py.probe_path(_norm(posixpath.join(base or "", *module.split(".")))) if base is not None else None
                if key:
                    self._py_edge(src, key, ["*"], "inferred", "importlib_literal", rel, line, flags)
                else:
                    self.unresolved.append({"path": rel, "spec": "." * level + module, "line": line, "scope": scope,
                                            "reason": "relative dynamic import not found"})
                continue
            # from-import
            if level > 0:
                base = self.py.relative_base(rel, level)
                if base is None:
                    self.unresolved.append({"path": rel, "spec": "." * level + module, "line": line, "scope": scope,
                                            "reason": "relative import beyond the repository root"})
                    continue
                target_dir = _norm(posixpath.join(base, *module.split("."))) if module else base
                if target_dir:
                    base_key = self.py.probe_path(target_dir)
                else:
                    base_key = "__init__.py" if "__init__.py" in self.files else None
                spec_label = "." * level + module
            else:
                base_key = self.py.resolve(module, rel)
                target_dir = None
                spec_label = module
            for name, local in imp.get("names") or []:
                if name == "*":
                    if base_key and not base_key.endswith("/"):
                        self.stars[rel][scope].append(base_key)
                        self._py_edge(src, base_key, ["*"], certainty, "star_import", rel, line, flags)
                    elif base_key is None:
                        tgt = self._py_missing(rel, module, line, scope, certainty) if level == 0 else None
                        if tgt:
                            self.g.add_edge(src, tgt, "imports", certainty, "python", "star_import", rel, line, names=["*"], **flags)
                        elif level:
                            self.unresolved.append({"path": rel, "spec": spec_label, "line": line, "scope": scope,
                                                    "reason": "relative module not found"})
                    continue
                sub = self.py.submodule(base_key, name) if base_key else None
                if sub is None and level == 0 and module:
                    sub = self.py.resolve(module + "." + name, rel) if (module + "." + name) in self.py.mods else None
                if sub:
                    self.bind[rel][scope][local] = ("pymod", sub)
                    self._py_edge(src, sub, ["*"], certainty, "from_import_module", rel, line, flags)
                    if base_key and not base_key.endswith("/"):
                        self._py_edge(src, base_key, [], certainty, "package_init", rel, line, flags)
                elif base_key and not base_key.endswith("/"):
                    self.bind[rel][scope][local] = ("pyname", base_key, name)
                    self._py_edge(src, base_key, [name], certainty, "from_import", rel, line, flags)
                else:
                    if level == 0:
                        tgt = self._py_missing(rel, module, line, scope, certainty, name=name)
                        if tgt:
                            self.g.add_edge(src, tgt, "imports", certainty, "python", "from_import", rel, line, names=[name], **flags)
                            self.bind[rel][scope][local] = ("ext", tgt)
                    else:
                        self.unresolved.append({"path": rel, "spec": spec_label + ":" + name, "line": line, "scope": scope,
                                                "reason": "relative import target not found"})

    def _label_matched_by_name(self):
        """Calls and references that rest on a package matched by name are no more certain than that match."""
        for e in self.g.edges:
            prov = e["provenance"]
            packages = self.matched_by_name.get(prov["path"]) if prov["adapter"] == "python" else None
            if packages and e["certainty"] == "observed":
                target = self.g.node_file(e["dst"]) or ""
                if any(target.startswith(p) for p in packages):
                    e["certainty"] = "inferred"

    def _py_edge(self, src, key, names, certainty, rule, rel, line, flags):
        if key.endswith("/"):
            return
        self.g.add_edge(src, file_id(key), "imports", certainty, "python", rule, rel, line, names=list(names), **flags)
        if rule != "package_init":
            for init in self._init_chain(key):
                if file_id(init) != src:
                    self.g.add_edge(src, file_id(init), "imports", certainty, "python", "package_init", rel, line,
                                    names=[], **flags)

    def _init_chain(self, key):
        """Ancestor package __init__.py files Python executes before importing the module at ``key``."""
        chain = []
        d = posixpath.dirname(key)
        if key.endswith(("/__init__.py", "/__init__.pyi")) or key in ("__init__.py", "__init__.pyi"):
            d = posixpath.dirname(d) if "/" in key else None
        while d:
            init = d + "/__init__.py"
            if init not in self.files:
                break
            chain.append(init)
            d = posixpath.dirname(d)
        return chain

    def _py_parent_inits(self, src, module, rel, line, flags):
        """Ancestor packages of an absolute ``import a.b.c`` (also covered by _init_chain for file targets)."""
        parts = module.split(".")
        for k in range(1, len(parts)):
            key = self.py.resolve(".".join(parts[:k]), rel)
            if key and not key.endswith("/"):
                self._py_edge(src, key, [], self.py.certainty(".".join(parts[:k]), rel, "observed"), "package_init",
                              rel, line, flags)

    def _py_missing(self, rel, module, line, scope, certainty, name=None):
        top = module.split(".")[0] if module else ""
        if not top:
            return None
        _, how, homes = self.py.outside_roots(module, rel)
        if how:
            reason = ("several packages in the repository have this name: " + ", ".join(h or "." for h in homes)
                      if how == "ambiguous" else "internal module not found")
            self.unresolved.append({"path": rel, "spec": module + (":" + name if name else ""), "line": line,
                                    "scope": scope, "reason": reason,
                                    "candidates": [(h + "/" if h else "") + top + "/" for h in homes]})
            return None
        if top in self.py.top_internal and top not in _STDLIB:
            self.unresolved.append({"path": rel, "spec": module + (":" + name if name else ""), "line": line,
                                    "scope": scope, "reason": "internal module not found"})
            return None
        if top in _STDLIB:
            nid = ext_id("python", top)
            self.g.add_node(nid, "external_package", top, None, ecosystem="python-stdlib", stdlib=True)
            return nid
        dist = py_dist(module)
        nid = ext_id("pypi", dist)
        self.g.add_node(nid, "external_package", dist, None, ecosystem="pypi", import_name=top)
        return nid

    # ------------------------------------------------------------------ JS imports
    def _js_imports(self, rel, f):
        src = file_id(rel)
        rules = {"named": "es_import", "namespace": "es_import", "side_effect": "es_import_side_effect",
                 "reexport": "es_reexport", "reexport_star": "es_reexport_star", "require": "require",
                 "require_side_effect": "require", "dynamic": "dynamic_import", "mock": "test_mock"}
        for imp in f.get("imports", []):
            spec = imp["spec"]
            kind = imp["kind"]
            scope = imp.get("scope") or MODULE
            line = imp.get("line")
            names = imp.get("names") or []
            certainty = "inferred" if imp.get("dynamic") else "observed"
            res = self.js.resolve(spec, rel)
            rule = rules.get(kind, "es_import")
            edge_kind = "references" if kind == "mock" else "imports"
            imported = [n[0] for n in names]
            flags = {"type_only": imp.get("type_only") or None}
            if res[0] == "file":
                tgt = res[1]
                self.g.add_edge(src, file_id(tgt), edge_kind, certainty, "js", rule, rel, line, names=imported,
                                resolution=res[2], **flags)
                if kind in ("reexport", "reexport_star", "mock"):
                    continue
                for imp_name, local in names:
                    if local == "*":
                        continue
                    if imp_name == "*":
                        self.bind[rel][scope][local] = ("jsmod", tgt)
                    else:
                        self.bind[rel][scope][local] = ("jsname", tgt, imp_name)
            elif res[0] == "ext":
                eid = res[1]
                eco = eid.split(":")[1]
                self.g.add_node(eid, "external_package", eid.split(":", 2)[2], None, ecosystem=eco,
                                builtin=True if eco == "node" else None)
                self.g.add_edge(src, eid, edge_kind, certainty, "js", rule, rel, line, names=imported, **flags)
                for _imp, local in names:
                    if local != "*":
                        self.bind[rel][scope][local] = ("ext", eid)
            else:
                internal_looking = spec.startswith(".") or spec.startswith("@/") or spec.startswith("~/") or "relative" in res[1] \
                    or "local package" in res[1]
                if internal_looking:
                    self.unresolved.append({"path": rel, "spec": spec, "line": line, "scope": scope, "reason": res[1]})

    # ------------------------------------------------------------------ name resolution
    def py_name(self, path, name, depth=0):
        key = (path, name)
        if key in self._py_memo:
            return self._py_memo[key]
        self._py_memo[key] = None
        result = None
        if depth <= 10:
            if name in self.top_syms.get(path, {}):
                result = self.top_syms[path][name]
            else:
                t = self.bind.get(path, {}).get(MODULE, {}).get(name)
                if t is not None:
                    result = self.target_node(path, t, depth + 1)
                else:
                    for sp in self.stars.get(path, {}).get(MODULE, []):
                        if not name.startswith("_"):
                            result = self.py_name(sp, name, depth + 1)
                            if result:
                                break
                    if result is None:
                        sub = self.py.submodule(path, name)
                        if sub and not sub.endswith("/"):
                            result = file_id(sub)
        self._py_memo[key] = result
        return result

    def js_name(self, path, name, depth=0):
        key = (path, name)
        if key in self._js_memo:
            return self._js_memo[key]
        self._js_memo[key] = None
        result = None
        f = self.facts.get(path)
        if f is None or depth > 10:
            pass
        elif f.get("lang") not in ("js", "ts"):
            result = file_id(path)
        else:
            ex = f.get("exports", {}).get(name)
            if ex:
                if "local" in ex:
                    local = ex["local"]
                    if local in self.top_syms.get(path, {}):
                        result = self.top_syms[path][local]
                    else:
                        t = self.bind.get(path, {}).get(MODULE, {}).get(local)
                        if t is not None:
                            result = self.target_node(path, t, depth + 1)
                elif "reexport" in ex:
                    res = self.js.resolve(ex["reexport"], path)
                    if res[0] == "file":
                        result = file_id(res[1]) if ex.get("name") == "*" else self.js_name(res[1], ex["name"], depth + 1)
                    elif res[0] == "ext":
                        result = res[1]
            elif name != "default":
                for r in f.get("reexports", []):
                    if r.get("star"):
                        res = self.js.resolve(r["spec"], path)
                        if res[0] == "file":
                            result = self.js_name(res[1], name, depth + 1)
                            if result:
                                break
                if result is None and name in self.top_syms.get(path, {}) and f.get("cjs"):
                    result = self.top_syms[path][name]
        self._js_memo[key] = result
        return result

    def target_node(self, path, t, depth=0):
        kind = t[0]
        if kind == "pyname":
            return self.py_name(t[1], t[2], depth)
        if kind == "pymod":
            return file_id(t[1]) if not t[1].endswith("/") else None
        if kind == "jsname":
            return self.js_name(t[1], t[2], depth)
        if kind == "jsmod":
            return file_id(t[1])
        if kind == "ext":
            return t[1]
        return None

    def lookup(self, rel, scope, name):
        b = self.bind.get(rel, {})
        t = b.get(scope, {}).get(name)
        if t is None and "." in scope:
            t = b.get(scope.split(".")[0], {}).get(name)
        if t is None:
            t = b.get(MODULE, {}).get(name)
        if t is not None:
            return t
        if name in self.top_syms.get(rel, {}):
            return ("local", rel, name)
        for sp in self.stars.get(rel, {}).get(MODULE, []):
            hit = self.py_name(sp, name)
            if hit:
                return ("node", hit)
        return None

    def resolve_chain(self, rel, scope, chain):
        parts = chain.split(".")
        base = parts[0]
        rest = parts[1:]
        if base in ("self", "cls") and "." in scope and rest:
            cls = scope.split(".")[0]
            return self.all_syms.get(rel, {}).get(cls + "." + rest[0])
        t = self.lookup(rel, scope, base)
        if t is None:
            return None
        if t[0] == "local":
            node = self.top_syms[rel][base]
            return self._member(node, rest)
        if t[0] == "node":
            return self._member(t[1], rest)
        if t[0] == "ext":
            return t[1]
        if t[0] == "pymod":
            key = t[1]
            while rest:
                sub = self.py.submodule(key, rest[0])
                if not sub:
                    break
                key = sub
                rest = rest[1:]
            if key.endswith("/"):
                return None
            if not rest:
                return file_id(key)
            node = self.py_name(key, rest[0])
            return self._member(node, rest[1:]) if node else None
        if t[0] == "jsmod":
            if not rest:
                return file_id(t[1])
            node = self.js_name(t[1], rest[0])
            return node
        node = self.target_node(rel, t)
        return self._member(node, rest) if node else None

    def resolve_ref(self, rel, scope, ref):
        if "." in ref:
            return self.resolve_chain(rel, scope or MODULE, ref)
        t = self.lookup(rel, scope or MODULE, ref)
        if t is None:
            return None
        if t[0] == "local":
            return self.top_syms[rel][ref]
        if t[0] == "node":
            return t[1]
        return self.target_node(rel, t)

    def _member(self, node, rest):
        if not node or not rest or not node.startswith("sym:"):
            return node
        n = self.g.nodes.get(node)
        if n and n["attrs"].get("symbol_kind") == "class":
            method = sym_id(n["path"], n["name"] + "." + rest[0])
            if method in self.g.nodes:
                return method
        return node

    # ------------------------------------------------------------------ references
    def _references(self, rel, f):
        adapter = "python" if f.get("lang") == "python" else "js"
        for scope, sc in f.get("scopes", {}).items():
            src = file_id(rel) if scope == MODULE else self.scope_node.get((rel, scope))
            if src is None:
                continue
            is_test = src.startswith("test:")
            calls = set(sc.get("calls", []))
            bare = sc.get("bare", {})
            chain_bases = {c.split(".")[0] for c in sc.get("attrs", {})}
            for name, line in sorted(sc.get("refs", {}).items()):
                t = self.lookup(rel, scope, name)
                if t is None:
                    continue
                if t[0] in ("pymod", "jsmod"):
                    if name in bare or name not in chain_bases:
                        node = self.target_node(rel, t)
                        if t[0] == "jsmod" and node:
                            dflt = self.js_name(t[1], "default")
                            if dflt and name in calls:
                                node = dflt
                        if node:
                            self.g.add_edge(src, node, "tests" if is_test and not node.startswith("ext:") else "references",
                                            "observed", adapter, "namespace_escape", rel, line)
                    continue
                if t[0] == "local":
                    node = self.top_syms[rel][name]
                    rule = "same_file_reference"
                elif t[0] == "node":
                    node = t[1]
                    rule = "star_import_reference"
                else:
                    node = self.target_node(rel, t)
                    rule = "name_reference"
                if not node:
                    continue
                if node.startswith("ext:"):
                    self.g.add_edge(src, node, "references", "observed", adapter, "external_binding", rel, line)
                    continue
                kind = "tests" if is_test else ("calls" if name in calls else "references")
                self.g.add_edge(src, node, kind, "observed", adapter, rule, rel, line)
            for chain, line in sorted(sc.get("attrs", {}).items()):
                node = self.resolve_chain(rel, scope, chain)
                if not node:
                    continue
                if node.startswith("ext:"):
                    self.g.add_edge(src, node, "references", "observed", adapter, "external_binding", rel, line)
                    continue
                kind = "tests" if is_test else ("calls" if chain in calls else "references")
                self.g.add_edge(src, node, kind, "observed", adapter, "attribute_reference", rel, line)

    # ------------------------------------------------------------------ routes, env, config, DB, deploy
    def _scope_src(self, rel, scope):
        if not scope or scope == MODULE:
            return file_id(rel)
        return self.scope_node.get((rel, scope), file_id(rel))

    def _runtime_edges(self):
        g = self.g
        routes_by_path = defaultdict(list)
        cfg_by_key = defaultdict(list)
        prisma_tables = {}
        for rel in sorted(self.facts):
            f = self.facts[rel]
            lang = f.get("lang")
            adapter = "python" if lang == "python" else ("js" if lang in ("js", "ts") else "generic")
            for r in f.get("routes", []):
                handler = None
                if r.get("handler"):
                    handler = self.scope_node.get((rel, r["handler"]))
                elif r.get("handler_ref"):
                    handler = self.resolve_ref(rel, r.get("scope") or MODULE, r["handler_ref"])
                for method in r.get("methods") or ["ANY"]:
                    rid = route_id(method, r["path"])
                    g.add_node(rid, "route", method + " " + normalize_route(r["path"]), rel, r.get("line"),
                               method=method, display_path=r["path"], framework=r.get("framework"))
                    g.add_edge(file_id(rel), rid, "defines", "observed", adapter, "route_definition", rel, r.get("line"))
                    g.add_edge(rid, handler or self._scope_src(rel, r.get("scope")), "exposes", "observed", adapter,
                               r.get("framework", "route") + "_route", rel, r.get("line"))
                    routes_by_path[normalize_route(r["path"])].append(rid)
            for e in f.get("env", []):
                nid = env_id(e["name"])
                g.add_node(nid, "env_var", e["name"], None)
                g.add_edge(self._scope_src(rel, e.get("scope")), nid, "configures", "observed", adapter,
                           "env_read" if not e.get("write") else "env_write", rel, e.get("line"),
                           required=e.get("required") or None, has_default=e.get("default") or None)
            for d in f.get("env_defs", []):
                nid = env_id(d["name"])
                g.add_node(nid, "env_var", d["name"], None)
                g.add_edge(file_id(rel), nid, "defines", "observed", "generic", "env_template", rel, d.get("line"))
            for k in f.get("config_keys", []):
                nid = cfg_id(rel, k["key"])
                g.add_node(nid, "config_key", k["key"], rel, k.get("line"), value_type=k.get("type"), value_hash=k.get("hash"),
                           leaf=k.get("leaf"))
                g.add_edge(file_id(rel), nid, "defines", "observed", "generic", "config_key", rel, k.get("line"))
                cfg_by_key[k["key"]].append(nid)
            for m in f.get("models", []):
                prisma_tables[m["name"].lower()] = m["table"]
                nid = db_id(m["table"])
                g.add_node(nid, "db_entity", m["table"], None)
                g.add_edge(file_id(rel), nid, "defines", "observed", "generic", "prisma_model", rel, m.get("line"))
            for d in f.get("ddl", []):
                if d.get("table"):
                    nid = db_id(d["table"])
                    g.add_node(nid, "db_entity", d["table"], None)
                    g.add_edge(file_id(rel), nid, "defines" if d["op"] in ("create_table", "create_view") else "references",
                               "observed", "generic", "ddl_" + d["op"], rel, d.get("line"))
            for s in f.get("symbols", []):
                if s.get("table"):
                    nid = db_id(s["table"])
                    g.add_node(nid, "db_entity", s["table"], None)
                    g.add_edge(sym_id(rel, s["name"]), nid, "references", "observed", adapter, "orm_" + (s.get("orm") or "model"),
                               rel, s.get("start"))
        for rel in sorted(self.facts):
            f = self.facts[rel]
            lang = f.get("lang")
            adapter = "python" if lang == "python" else ("js" if lang in ("js", "ts") else "generic")
            for c in f.get("consumers", []):
                norm = normalize_route(c["path"])
                targets = list(routes_by_path.get(norm, []))
                rule = "http_path_match"
                if not targets:
                    for path, rids in routes_by_path.items():
                        if path.count("/") >= 2 and (norm.endswith(path) and norm[: -len(path)].count("{}") == 0):
                            targets.extend(rids)
                            rule = "http_path_suffix_match"
                for rid in sorted(set(targets)):
                    rmethod = rid.split(" ", 1)[0][len("route:"):]
                    if c.get("method") and rmethod != "ANY" and c["method"] != "ANY" and c["method"] != rmethod:
                        continue
                    if g.nodes.get(rid, {}).get("path") == rel:
                        continue
                    src = self._scope_src(rel, c.get("scope"))
                    g.add_edge(src, rid, "tests" if src.startswith("test:") else "consumes", "inferred", adapter, rule, rel,
                               c.get("line"), method=c.get("method"))
            for c in f.get("config_refs", []):
                key = c["key"]
                hits = list(cfg_by_key.get(key, []))
                if not hits and key.count(".") >= 1:
                    hits = [n for k2, ns in cfg_by_key.items() if k2.endswith("." + key) for n in ns]
                for nid in sorted(set(hits))[:20]:
                    g.add_edge(self._scope_src(rel, c.get("scope")), nid, "configures", "inferred", adapter,
                               "config_key_match", rel, c.get("line"))
            for s in f.get("sql", []):
                nid = db_id(s["table"].split(".")[-1]) if db_id(s["table"]) not in g.nodes else db_id(s["table"])
                g.add_node(nid, "db_entity", nid[3:], None)
                g.add_edge(self._scope_src(rel, s.get("scope")), nid, "consumes", "inferred", adapter, "sql_string", rel,
                           s.get("line"), op=s.get("op"))
            for u in f.get("db_usage", []):
                table = prisma_tables.get(u["model"].lower(), u["model"].lower())
                nid = db_id(table)
                g.add_node(nid, "db_entity", table, None)
                g.add_edge(self._scope_src(rel, u.get("scope")), nid, "consumes", "inferred", adapter, "prisma_client", rel,
                           u.get("line"), op=u.get("op"))
            if f.get("deploy_refs"):
                self._deploy(rel, f)
        self._next_routes()

    def _deploy(self, rel, f):
        g = self.g
        aid = art_id(rel)
        kind = "docker_image" if f.get("lang") == "dockerfile" else "ci_workflow"
        g.add_node(aid, "artifact", rel, rel, artifact_kind=kind, path_filters=f.get("path_filters") or None,
                   images=[i["image"] for i in f.get("images", [])] or None)
        g.add_edge(aid, file_id(rel), "depends_on", "observed", "generic", "artifact_definition", rel, 1)
        base_dir = posixpath.dirname(rel)
        files_sorted = sorted(self.files)
        for ref in f.get("deploy_refs", []):
            if ref.get("module"):
                key = self.py.resolve(ref["module"], rel)
                if key and not key.endswith("/"):
                    g.add_edge(aid, file_id(key), "deploys", "observed", "generic", ref["rule"], rel, ref.get("line"))
                continue
            path = ref.get("path", "").strip()
            if not path or path in (".", "./", "/") or ".." in path.split("/"):
                if path in (".", "./"):
                    self.notes.append("%s copies its whole build context; per-file deploy edges were not created" % rel)
                continue
            for base in ([base_dir, ""] if base_dir else [""]):
                cand = _norm(posixpath.join(base, path.lstrip("/")))
                if not cand:
                    continue
                if cand in self.files:
                    g.add_edge(aid, file_id(cand), "deploys", "observed" if not ref.get("candidate") else "inferred",
                               "generic", ref["rule"], rel, ref.get("line"))
                    break
                prefix = cand.rstrip("/") + "/"
                under = [x for x in files_sorted if x.startswith(prefix)]
                if under and not ref.get("candidate"):
                    for x in under[:300]:
                        g.add_edge(aid, file_id(x), "deploys", "observed", "generic", ref["rule"], rel, ref.get("line"))
                    if len(under) > 300:
                        self.notes.append("%s copies %d files under %s; only 300 deploy edges recorded" % (rel, len(under), prefix))
                    break

    def _next_routes(self):
        g = self.g
        next_dirs = set()
        for rel, f in self.facts.items():
            if f.get("lang") == "package_json" and f.get("package", {}).get("has_next"):
                next_dirs.add(posixpath.dirname(rel))
        if not next_dirs:
            return
        for rel in sorted(self.facts):
            f = self.facts[rel]
            if f.get("lang") not in ("js", "ts"):
                continue
            pkg_dir = None
            for d in sorted(next_dirs, key=len, reverse=True):
                if d == "" or rel.startswith(d + "/"):
                    pkg_dir = d
                    break
            if pkg_dir is None:
                continue
            sub = rel[len(pkg_dir) + 1:] if pkg_dir else rel
            if sub.startswith("src/"):
                sub = sub[4:]
            parts = sub.split("/")
            stem = posixpath.splitext(parts[-1])[0]
            methods = None
            if parts[0] == "pages" and not stem.startswith("_"):
                segs = parts[1:-1] + ([] if stem == "index" else [stem])
                methods = ["ANY"] if parts[1:2] == ["api"] else ["GET"]
            elif parts[0] == "app" and stem in ("page", "route"):
                segs = [p for p in parts[1:-1] if not (p.startswith("(") and p.endswith(")")) and not p.startswith("@")]
                if stem == "route":
                    methods = sorted(m for m in f.get("exports", {}) if m in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")) or ["ANY"]
                else:
                    methods = ["GET"]
            else:
                continue
            path = "/" + "/".join(segs)
            for method in methods:
                rid = route_id(method, path)
                g.add_node(rid, "route", method + " " + normalize_route(path), rel, 1, method=method, display_path=path,
                           framework="nextjs")
                g.add_edge(file_id(rel), rid, "defines", "inferred", "js", "nextjs_file_route", rel, 1)
                handler = self.top_syms.get(rel, {}).get(method) if stem == "route" else None
                g.add_edge(rid, handler or file_id(rel), "exposes", "inferred", "js", "nextjs_file_route", rel, 1)

    # ------------------------------------------------------------------ manifests, packages
    def _manifests(self):
        g = self.g
        for rel in sorted(self.facts):
            f = self.facts[rel]
            lang = f.get("lang")
            for d in f.get("deps", []):
                nid = ext_id(d["ecosystem"], d["name"])
                g.add_node(nid, "external_package", d["name"], None, ecosystem=d["ecosystem"])
                g.add_edge(file_id(rel), nid, "depends_on", "observed", "generic", "manifest_" + d["group"].split(":")[0],
                           rel, d.get("line"), spec=d.get("spec"))
            if lang == "package_json":
                pkg = f.get("package", {})
                name = pkg.get("name")
                if not name:
                    continue
                d = posixpath.dirname(rel)
                published = not pkg.get("private") and not (d == "" and pkg.get("workspaces"))
                mid = mod_id("npm", name)
                g.add_node(mid, "module", name, rel, 1, published=published, private=pkg.get("private") or None,
                           workspace=self.js.in_workspace(d) if d else None)
                g.add_edge(mid, file_id(rel), "depends_on", "observed", "generic", "package_manifest", rel, 1)
                entry = self.js._local_package(d, "") if d else None
                if entry:
                    g.add_edge(mid, file_id(entry), "depends_on", "observed", "linker", "package_entry", rel, 1)
            elif lang == "pyproject":
                pkg = f.get("package", {})
                if pkg.get("name"):
                    mid = mod_id("pypi", normalize_pypi(pkg["name"]))
                    g.add_node(mid, "module", pkg["name"], rel, 1, published=True)
                    g.add_edge(mid, file_id(rel), "depends_on", "observed", "generic", "package_manifest", rel, 1)

    # ------------------------------------------------------------------ tests by convention
    def _test_conventions(self):
        g = self.g
        sources = defaultdict(list)
        for rel in sorted(self.facts):
            f = self.facts[rel]
            if f.get("lang") in ("python", "js", "ts") and not f.get("is_test"):
                stem = posixpath.splitext(rel.split("/")[-1])[0]
                if stem in ("__init__", "index"):
                    stem = rel.split("/")[-2] if "/" in rel else stem
                sources[(f.get("lang") == "python", stem)].append(rel)
        for rel in sorted(self.facts):
            f = self.facts[rel]
            if not f.get("is_test") or f.get("lang") not in ("python", "js", "ts"):
                continue
            name = rel.split("/")[-1]
            is_py = f.get("lang") == "python"
            if is_py:
                stem = posixpath.splitext(name)[0]
                if stem.startswith("test_"):
                    stem = stem[5:]
                elif stem.endswith("_test"):
                    stem = stem[:-5]
                else:
                    continue
            else:
                m = re.match(r"^(.*?)\.(test|spec)\.[cm]?[jt]sx?$", name)
                if not m:
                    continue
                stem = m.group(1)
            cands = sources.get((is_py, stem), [])
            if not cands:
                continue
            test_dir = posixpath.dirname(rel)

            def closeness(c):
                common = posixpath.commonprefix([test_dir + "/", posixpath.dirname(c) + "/"])
                return (-common.count("/"), c)
            ranked = sorted(cands, key=closeness)
            if len(ranked) > 1 and closeness(ranked[0])[0] == closeness(ranked[1])[0]:
                continue
            target = ranked[0]
            existing = any(self.g.edges[i]["dst"] == file_id(target) for i in self.g.out.get(file_id(rel), []))
            if not existing:
                g.add_edge(file_id(rel), file_id(target), "tests", "inferred", "convention", "naming_convention", rel, 1)
