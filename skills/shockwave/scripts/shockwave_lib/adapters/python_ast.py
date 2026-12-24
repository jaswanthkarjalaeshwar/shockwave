"""Python adapter: extracts facts with the ``ast`` module. Source is parsed, never executed.

Facts: imports (static, conditional, type-checking, literal dynamic imports), top-level
definitions with line ranges and signatures, class fields, ``__all__``, per-scope name
and attribute references, environment variables, Flask/FastAPI/Django routes, HTTP
client calls, SQL table references in string literals, configuration key lookups,
dynamic and reflective constructs (recorded as uncertainty), and test functions.
"""

from __future__ import annotations

import ast
import re

from ..util import sha256_text

ADAPTER_VERSION = "py-1"
MODULE_SCOPE = "<module>"

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
ROUTE_ATTRS = HTTP_METHODS | {"route", "api_route", "websocket", "trace"}
_CONFIG_BASE = re.compile(r"(?i)(conf|config|settings|cfg|options)")
_AUTH_DECORATOR = re.compile(
    r"(?i)(login_required|requires?_auth|auth_required|permissions?_required|jwt_required|token_required|"
    r"authenticated|authorize|roles?_required|admin_required|csrf_exempt|csrf_protect|staff_member_required|"
    r"user_passes_test|fresh_jwt_required|requires_permission|has_permission)")
_AUTH_DEP = re.compile(r"(?i)(auth|user|token|permission|scope|session|login|current)")
_SQL_START = re.compile(r"^\s*(select|insert|update|delete|with|create|alter|drop|merge|replace)\b", re.I)
_SQL_TABLE = re.compile(r"\b(from|join|into|update|table)\s+(?:if\s+(?:not\s+)?exists\s+)?([`\"\[]?[A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*)?[`\"\]]?)", re.I)
_SQL_SKIP = {"select", "where", "set", "values", "as", "on", "the", "a", "and", "or", "not", "exists", "if"}
_DI_NAMES = {"inject", "injectable", "provide", "provider", "autowired", "autowire"}


def _chain(node):
    """Dotted name for Name/Attribute chains, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _unparse(node, limit=160):
    if node is None:
        return None
    try:
        text = ast.unparse(node)
    except (RecursionError, ValueError, AttributeError, TypeError):
        return "<unparseable>"
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _const_str(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _url_path(node):
    """Extract an HTTP path from a literal, f-string or concatenation. Returns '/x/{}' or None."""
    text = None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        text = node.value
    elif isinstance(node, ast.JoinedStr):
        pieces = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                pieces.append(v.value)
            else:
                pieces.append("{}")
        text = "".join(pieces)
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _url_path(node.left)
        right = node.right
        rtext = right.value if isinstance(right, ast.Constant) and isinstance(right.value, str) else None
        if rtext is not None:
            text = (left or "{}") + rtext
        elif left:
            text = left + "{}"
    if not text:
        return None
    m = re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://[^/]*(/.*)?$", text)
    if m:
        text = m.group(1) or "/"
    while text.startswith("{}"):
        text = text[2:]
    if not text.startswith("/") or len(text) > 300 or " " in text:
        return None
    return text.split("?")[0].split("#")[0]


def sql_tables(text: str):
    if not text or not _SQL_START.match(text[:200]):
        return []
    out = []
    head = text[:10000]
    op = head.strip().split(None, 1)[0].lower()
    for m in _SQL_TABLE.finditer(head):
        raw = m.group(2).strip('`"[]')
        name = raw.lower()
        if name.split(".")[-1] in _SQL_SKIP:
            continue
        out.append((name, op))
    return out


def _signature(fn):
    a = fn.args
    params = []
    positional = list(a.posonlyargs) + list(a.args)
    n_def = len(a.defaults)
    for idx, arg in enumerate(positional):
        params.append({
            "name": arg.arg,
            "kind": "posonly" if idx < len(a.posonlyargs) else "pos",
            "default": idx >= len(positional) - n_def,
            "annotation": _unparse(arg.annotation, 80),
        })
    if a.vararg:
        params.append({"name": a.vararg.arg, "kind": "var_pos", "default": True, "annotation": _unparse(a.vararg.annotation, 80)})
    for arg, dflt in zip(a.kwonlyargs, a.kw_defaults):
        params.append({"name": arg.arg, "kind": "kwonly", "default": dflt is not None, "annotation": _unparse(arg.annotation, 80)})
    if a.kwarg:
        params.append({"name": a.kwarg.arg, "kind": "var_kw", "default": True, "annotation": _unparse(a.kwarg.annotation, 80)})
    return {"params": params, "returns": _unparse(fn.returns, 80), "async": isinstance(fn, ast.AsyncFunctionDef)}


def _auth_markers(fn):
    marks = []
    for dec in getattr(fn, "decorator_list", []):
        target = dec.func if isinstance(dec, ast.Call) else dec
        name = _chain(target) or ""
        if _AUTH_DECORATOR.search(name.split(".")[-1]):
            marks.append("decorator:" + name)
    args = getattr(fn, "args", None)
    if args is not None:
        defaults = list(args.defaults) + [d for d in args.kw_defaults if d is not None]
        for d in defaults:
            if isinstance(d, ast.Call) and (_chain(d.func) or "").split(".")[-1] in ("Depends", "Security") and d.args:
                dep = _chain(d.args[0]) or ""
                if _AUTH_DEP.search(dep):
                    marks.append("dependency:" + dep)
    return marks


class _Collector:
    def __init__(self, rel, lines, is_test):
        self.rel = rel
        self.lines = lines
        self.is_test = is_test
        self.facts = {
            "lang": "python", "adapter": ADAPTER_VERSION,
            "parse": {"ok": True, "mode": "ast", "error": None},
            "symbols": [], "imports": [], "all": None, "scopes": {}, "env": [], "routes": [], "consumers": [],
            "sql": [], "config_refs": [], "dynamic": [], "tests": [], "module_lines": [], "is_test": is_test,
        }
        self.router_prefix = {}

    # -------------------------------------------------------------- helpers
    def scope(self, name):
        sc = self.facts["scopes"].get(name)
        if sc is None:
            sc = {"refs": {}, "attrs": {}, "calls": [], "bare": {}}
            self.facts["scopes"][name] = sc
        return sc

    def sym_hash(self, start, end):
        body = "\n".join(ln.rstrip() for ln in self.lines[start - 1:end])
        return sha256_text(body)[:16]

    def add_symbol(self, name, kind, node, parent=None, extra=None):
        start = node.lineno
        decs = getattr(node, "decorator_list", None) or []
        if decs:
            start = min(start, min(d.lineno for d in decs))
        end = getattr(node, "end_lineno", None) or node.lineno
        sym = {"name": name, "kind": kind, "start": start, "end": end, "parent": parent,
               "exported": not name.split(".")[-1].startswith("_"), "hash": self.sym_hash(start, end)}
        if extra:
            sym.update(extra)
        self.facts["symbols"].append(sym)
        return sym

    # -------------------------------------------------------------- reference walk
    def collect(self, node, scope_name, type_only=False):
        sc = self.scope(scope_name)
        refs, attrs, calls, bare = sc["refs"], sc["attrs"], sc["calls"], sc["bare"]
        attr_bases = set()
        inner = set()
        inner_sub = set()
        decorators = set()
        for sub in ast.walk(node):
            if isinstance(sub, ast.Attribute):
                attr_bases.add(id(sub.value))
                if isinstance(sub.value, ast.Attribute):
                    inner.add(id(sub.value))
            elif isinstance(sub, ast.Subscript) and isinstance(sub.value, ast.Subscript):
                inner_sub.add(id(sub.value))
            elif isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                decorators.update(id(d) for d in sub.decorator_list)
        call_set = set(calls)
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name):
                if isinstance(sub.ctx, ast.Load):
                    if sub.id not in refs:
                        refs[sub.id] = sub.lineno
                    if id(sub) not in attr_bases and sub.id not in bare:
                        bare[sub.id] = sub.lineno
            elif isinstance(sub, ast.Attribute):
                if id(sub) not in inner:
                    ch = _chain(sub)
                    if ch and ch not in attrs:
                        attrs[ch] = sub.lineno
            elif isinstance(sub, ast.Call):
                self._call(sub, scope_name, call_set, id(sub) in decorators)
            elif isinstance(sub, ast.Subscript) and id(sub) not in inner_sub:
                self._subscript(sub, scope_name)
            elif isinstance(sub, ast.Constant) and isinstance(sub.value, str) and len(sub.value) > 6:
                for table, op in sql_tables(sub.value):
                    self.facts["sql"].append({"table": table, "op": op, "line": sub.lineno, "scope": scope_name})
            elif isinstance(sub, (ast.Import, ast.ImportFrom)) and scope_name != MODULE_SCOPE:
                self.add_import(sub, scope_name, type_only=type_only)
        sc["calls"] = sorted(call_set)

    def _call(self, node, scope_name, call_set, is_decorator=False):
        fname = _chain(node.func)
        if fname:
            call_set.add(fname)
        last = fname.split(".")[-1] if fname else (node.func.attr if isinstance(node.func, ast.Attribute) else None)
        # environment variables
        if fname in ("os.environ.get", "os.getenv", "environ.get", "getenv", "os.environ.setdefault",
                     "environ.setdefault", "os.environ.pop", "environ.pop") and node.args:
            key = _const_str(node.args[0])
            if key:
                has_default = len(node.args) > 1 or any(k.arg == "default" for k in node.keywords)
                self.facts["env"].append({"name": key, "line": node.lineno, "scope": scope_name,
                                          "required": False, "default": has_default})
        # dynamic imports
        if fname in ("importlib.import_module", "import_module", "__import__"):
            lit = _const_str(node.args[0]) if node.args else None
            if lit:
                package = None
                for kw in node.keywords:
                    if kw.arg == "package":
                        package = _const_str(kw.value)
                if len(node.args) > 1 and fname != "__import__":
                    package = package or _const_str(node.args[1])
                level = len(lit) - len(lit.lstrip("."))
                self.facts["imports"].append({
                    "kind": "dynamic", "module": lit.lstrip("."), "level": level, "names": None, "bind": None,
                    "line": node.lineno, "scope": scope_name, "type_only": False, "dynamic": True,
                    "conditional": False, "package": package})
            else:
                self.facts["dynamic"].append({"kind": "dynamic_import", "line": node.lineno, "scope": scope_name,
                                              "detail": "%s() with a non-literal module name" % fname})
        elif fname in ("getattr", "setattr", "hasattr", "delattr") and len(node.args) >= 2 and _const_str(node.args[1]) is None:
            self.facts["dynamic"].append({"kind": "reflection", "line": node.lineno, "scope": scope_name,
                                          "detail": "%s() with a non-literal attribute name" % fname})
        elif fname in ("eval", "exec", "compile"):
            self.facts["dynamic"].append({"kind": "dynamic_code", "line": node.lineno, "scope": scope_name,
                                          "detail": "%s() call in analysed source" % fname})
        elif last in ("resolve", "get_service", "provide", "inject") and fname and fname.split(".")[0].lower() in (
                "container", "injector", "services", "service_locator", "locator", "di", "providers"):
            self.facts["dynamic"].append({"kind": "dependency_injection", "line": node.lineno, "scope": scope_name,
                                          "detail": "service lookup through %s" % fname})
        # HTTP client calls / test clients
        if isinstance(node.func, ast.Attribute) and node.args and not is_decorator:
            attr = node.func.attr
            method = None
            target = None
            if attr in HTTP_METHODS:
                method, target = attr.upper(), node.args[0]
            elif attr == "request" and len(node.args) >= 2:
                m = _const_str(node.args[0])
                if m and m.upper() in {x.upper() for x in HTTP_METHODS}:
                    method, target = m.upper(), node.args[1]
            if target is not None:
                path = _url_path(target)
                if path:
                    self.facts["consumers"].append({"method": method, "path": path, "line": node.lineno,
                                                    "scope": scope_name, "via": fname or attr})
        # configuration lookups: config.get("a.b") or config.get("section", "key")
        if isinstance(node.func, ast.Attribute) and node.func.attr in ("get", "getint", "getfloat", "getboolean", "getlist"):
            base = _chain(node.func.value) or ""
            if base and _CONFIG_BASE.search(base.split(".")[-1]) and node.args:
                first = _const_str(node.args[0])
                second = _const_str(node.args[1]) if len(node.args) > 1 else None
                parser_style = node.func.attr != "get" or "parser" in base.lower()
                key = (first + "." + second) if (first and second and parser_style) else first
                if key:
                    self.facts["config_refs"].append({"key": key, "line": node.lineno, "scope": scope_name})

    def _subscript(self, node, scope_name):
        value = node.value
        key = _const_str(node.slice) if not isinstance(node.slice, ast.Tuple) else None
        vchain = _chain(value)
        if vchain in ("os.environ", "environ") and key:
            required = isinstance(node.ctx, ast.Load)
            self.facts["env"].append({"name": key, "line": node.lineno, "scope": scope_name,
                                      "required": required, "default": False,
                                      "write": isinstance(node.ctx, ast.Store)})
            return
        if vchain == "sys.modules" and key is None:
            self.facts["dynamic"].append({"kind": "reflection", "line": node.lineno, "scope": scope_name,
                                          "detail": "sys.modules lookup with a non-literal key"})
            return
        if isinstance(value, ast.Call) and _chain(value.func) in ("globals", "locals", "vars") and key is None:
            self.facts["dynamic"].append({"kind": "reflection", "line": node.lineno, "scope": scope_name,
                                          "detail": "%s()[...] lookup" % _chain(value.func)})
            return
        if key and isinstance(node.ctx, ast.Load):
            keys = [key]
            cur = value
            while isinstance(cur, ast.Subscript):
                k = _const_str(cur.slice)
                if k is None:
                    return
                keys.append(k)
                cur = cur.value
            base = _chain(cur)
            if base and _CONFIG_BASE.search(base.split(".")[-1]) and len(keys) >= 1:
                self.facts["config_refs"].append({"key": ".".join(reversed(keys)), "line": node.lineno,
                                                  "scope": scope_name})

    # -------------------------------------------------------------- imports
    def add_import(self, node, scope_name, conditional=False, type_only=False):
        if isinstance(node, ast.Import):
            for alias in node.names:
                self.facts["imports"].append({
                    "kind": "import", "module": alias.name, "level": 0, "names": None,
                    "bind": alias.asname or alias.name.split(".")[0], "alias": bool(alias.asname),
                    "line": node.lineno, "scope": scope_name, "type_only": type_only, "dynamic": False,
                    "conditional": conditional})
        else:
            self.facts["imports"].append({
                "kind": "from", "module": node.module or "", "level": node.level or 0,
                "names": [[a.name, a.asname or a.name] for a in node.names], "bind": None,
                "line": node.lineno, "scope": scope_name, "type_only": type_only, "dynamic": False,
                "conditional": conditional})

    # -------------------------------------------------------------- definitions
    def function(self, node, name, parent=None):
        extra = {"sig": _signature(node), "decorators": [(_chain(d.func if isinstance(d, ast.Call) else d) or "?")
                                                         for d in node.decorator_list]}
        auth = _auth_markers(node)
        if auth:
            extra["auth"] = auth
        sym = self.add_symbol(name, "method" if parent else "function", node, parent=parent, extra=extra)
        self.collect(node, name)
        self.routes_from_decorators(node, name)
        if self.is_test and name.split(".")[-1].startswith("test"):
            test_id = self.rel + "::" + name.replace(".", "::")
            self.facts["tests"].append({"name": name, "id": test_id, "line": sym["start"], "end": sym["end"],
                                        "scope": name})
        return sym

    def klass(self, node):
        bases = [(_chain(b) or _unparse(b, 60)) for b in node.bases]
        decorators = [(_chain(d.func if isinstance(d, ast.Call) else d) or "?") for d in node.decorator_list]
        fields = []
        table = None
        orm = None
        meta_table = None
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                fields.append({"name": stmt.target.id, "annotation": _unparse(stmt.annotation, 80),
                               "default": stmt.value is not None})
            elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                tname = stmt.targets[0].id
                if tname == "__tablename__":
                    table = _const_str(stmt.value)
                elif isinstance(stmt.value, ast.Call):
                    call = _chain(stmt.value.func) or ""
                    kws = sorted(k.arg for k in stmt.value.keywords if k.arg)
                    fields.append({"name": tname, "call": call.split(".")[-1], "kwargs": kws,
                                   "args": len(stmt.value.args)})
            elif isinstance(stmt, ast.ClassDef) and stmt.name == "Meta":
                for s2 in stmt.body:
                    if isinstance(s2, ast.Assign) and len(s2.targets) == 1 and isinstance(s2.targets[0], ast.Name) \
                            and s2.targets[0].id == "db_table":
                        meta_table = _const_str(s2.value)
        base_names = [b.split(".")[-1] for b in bases if b]
        kind_tags = []
        if any(b in ("BaseModel", "BaseSettings") for b in base_names):
            kind_tags.append("pydantic")
        if any(d.split(".")[-1] in ("dataclass", "dataclasses") for d in decorators) or any(
                d.split(".")[-1] in ("define", "frozen", "attrs", "s") and d.split(".")[0] in ("attr", "attrs") for d in decorators):
            kind_tags.append("dataclass")
        if "TypedDict" in base_names:
            kind_tags.append("typeddict")
        if any(b == "Model" for b in base_names) and any((b or "").startswith("models.") for b in bases):
            orm = "django"
            if not meta_table:
                app = self.rel.split("/")[-2] if "/" in self.rel else ""
                meta_table = ((app + "_") if app else "") + node.name.lower()
        if orm is None and table:
            orm = "sqlalchemy"
        extra = {"bases": bases, "decorators": decorators, "fields": fields, "tags": kind_tags}
        if orm:
            extra["orm"] = orm
            extra["table"] = (table or meta_table or "").lower() or None
        auth = _auth_markers(node)
        if auth:
            extra["auth"] = auth
        self.add_symbol(node.name, "class", node, extra=extra)
        is_test_class = self.is_test and (node.name.startswith("Test") or any(b.endswith("TestCase") for b in base_names))
        class_level = []
        for stmt in node.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = node.name + "." + stmt.name
                self.function(stmt, qual, parent=node.name)
            else:
                class_level.append(stmt)
        for dec in node.decorator_list:
            self.collect(dec, node.name)
        for b in node.bases:
            self.collect(b, node.name)
        for kw in node.keywords:
            self.collect(kw.value, node.name)
        for stmt in class_level:
            self.collect(stmt, node.name)
        if self.is_test and not is_test_class:
            self.facts["tests"] = [t for t in self.facts["tests"]
                                   if not t["name"].startswith(node.name + ".")]

    def routes_from_decorators(self, node, handler):
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                continue
            attr = dec.func.attr
            if attr not in ROUTE_ATTRS or not dec.args:
                continue
            path = _const_str(dec.args[0])
            if path is None or not (path.startswith("/") or path == ""):
                continue
            receiver = _chain(dec.func.value) or ""
            if attr in HTTP_METHODS or attr == "trace":
                methods = [attr.upper()]
            elif attr == "websocket":
                methods = ["WS"]
            else:
                methods = ["GET"]
                for kw in dec.keywords:
                    if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple, ast.Set)):
                        ms = [_const_str(e) for e in kw.value.elts]
                        ms = [m.upper() for m in ms if m]
                        if ms:
                            methods = sorted(set(ms))
            framework = "fastapi" if attr in HTTP_METHODS and receiver.split(".")[-1] in ("router", "api", "app") else "flask"
            if attr == "route":
                framework = "flask"
            self.facts["routes"].append({"methods": methods, "path": path, "handler": handler, "framework": framework,
                                         "line": dec.lineno, "receiver": receiver, "scope": handler})

    def django_urls(self, node):
        if not isinstance(node, (ast.List, ast.Tuple)):
            return
        for elt in node.elts:
            if not isinstance(elt, ast.Call) or not elt.args:
                continue
            fname = (_chain(elt.func) or "").split(".")[-1]
            if fname not in ("path", "re_path", "url"):
                continue
            pattern = _const_str(elt.args[0])
            if pattern is None:
                continue
            handler_ref = None
            include = None
            if len(elt.args) > 1:
                view = elt.args[1]
                if isinstance(view, ast.Call):
                    vname = _chain(view.func) or ""
                    if vname.split(".")[-1] == "include":
                        include = _const_str(view.args[0]) if view.args else None
                    elif vname.endswith(".as_view"):
                        handler_ref = vname[: -len(".as_view")]
                else:
                    handler_ref = _chain(view)
            path = pattern.lstrip("^").rstrip("$")
            path = "/" + path.lstrip("/")
            self.facts["routes"].append({"methods": ["ANY"], "path": path, "handler": None, "handler_ref": handler_ref,
                                         "framework": "django", "line": elt.lineno, "include": include,
                                         "scope": MODULE_SCOPE})

    # -------------------------------------------------------------- module walk
    def module(self, tree):
        body = tree.body
        if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
                and isinstance(body[0].value.value, str):
            self.facts["module_lines"].append({"kind": "docstring", "start": body[0].lineno,
                                               "end": body[0].end_lineno or body[0].lineno})
            body = body[1:]
        # router prefixes first (APIRouter(prefix=...), Blueprint(url_prefix=...))
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) \
                    and isinstance(stmt.value, ast.Call):
                for kw in stmt.value.keywords:
                    if kw.arg in ("prefix", "url_prefix"):
                        val = _const_str(kw.value)
                        if val:
                            self.router_prefix[stmt.targets[0].id] = val
        self.statements(body, conditional=False, type_only=False)
        for route in self.facts["routes"]:
            recv = route.get("receiver") or ""
            prefix = self.router_prefix.get(recv)
            if prefix:
                route["path"] = prefix.rstrip("/") + ("/" + route["path"].lstrip("/") if route["path"] else "")
                route["prefix_applied"] = prefix

    def statements(self, stmts, conditional, type_only, main=False):
        for stmt in stmts:
            start = stmt.lineno
            end = getattr(stmt, "end_lineno", None) or start
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.function(stmt, stmt.name)
            elif isinstance(stmt, ast.ClassDef):
                self.klass(stmt)
            elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
                self.add_import(stmt, MODULE_SCOPE, conditional=conditional, type_only=type_only)
                self.facts["module_lines"].append({"kind": "import", "start": start, "end": end})
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and not main:
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                names = []
                for t in targets:
                    if isinstance(t, ast.Name):
                        names.append(t.id)
                    elif isinstance(t, (ast.Tuple, ast.List)):
                        names.extend(e.id for e in t.elts if isinstance(e, ast.Name))
                if "__all__" in names:
                    vals = []
                    value = stmt.value
                    if isinstance(value, (ast.List, ast.Tuple)):
                        vals = [_const_str(e) for e in value.elts]
                        vals = [v for v in vals if v]
                    if isinstance(stmt, ast.AugAssign) and self.facts["all"] is not None:
                        self.facts["all"] = sorted(set(self.facts["all"]) | set(vals))
                    else:
                        self.facts["all"] = sorted(set(vals))
                    self.facts["module_lines"].append({"kind": "all", "start": start, "end": end})
                    continue
                if "urlpatterns" in names and stmt.value is not None:
                    self.django_urls(stmt.value)
                if not names:
                    self.collect(stmt, MODULE_SCOPE)
                    self.facts["module_lines"].append({"kind": "other", "start": start, "end": end})
                    continue
                for nm in names:
                    if isinstance(stmt, ast.AugAssign) and any(s["name"] == nm for s in self.facts["symbols"]):
                        self.collect(stmt, nm)
                        continue
                    self.add_symbol(nm, "variable", stmt, extra={"value": _unparse(stmt.value, 80) if stmt.value is not None else None})
                    if stmt.value is not None:
                        self.collect(stmt.value, nm)
                    if isinstance(stmt, ast.AnnAssign) and stmt.annotation is not None:
                        self.collect(stmt.annotation, nm)
            elif isinstance(stmt, ast.If):
                test_src = _unparse(stmt.test, 120) or ""
                is_main = "__name__" in test_src and "__main__" in test_src
                is_tc = "TYPE_CHECKING" in test_src
                self.collect(stmt.test, MODULE_SCOPE)
                if is_main:
                    self.facts["module_lines"].append({"kind": "main", "start": start, "end": end})
                    for s in stmt.body:
                        self.collect(s, MODULE_SCOPE)
                    self.statements(stmt.orelse, True, type_only)
                else:
                    self.statements(stmt.body, True, type_only or is_tc)
                    self.statements(stmt.orelse, True, type_only)
                    self.facts["module_lines"].append({"kind": "control", "start": start, "end": stmt.test.end_lineno or start})
            elif isinstance(stmt, ast.Try) or type(stmt).__name__ == "TryStar":
                self.statements(stmt.body, True, type_only)
                for h in stmt.handlers:
                    if h.type is not None:
                        self.collect(h.type, MODULE_SCOPE)
                    self.statements(h.body, True, type_only)
                self.statements(stmt.orelse, True, type_only)
                self.statements(stmt.finalbody, True, type_only)
                self.facts["module_lines"].append({"kind": "control", "start": start, "end": start})
            elif isinstance(stmt, (ast.With, ast.AsyncWith, ast.For, ast.AsyncFor, ast.While)):
                header = [getattr(stmt, "iter", None), getattr(stmt, "test", None)] + [
                    getattr(i, "context_expr", None) for i in getattr(stmt, "items", [])]
                for h in header:
                    if h is not None:
                        self.collect(h, MODULE_SCOPE)
                self.statements(stmt.body, True, type_only)
                self.statements(getattr(stmt, "orelse", []), True, type_only)
                self.facts["module_lines"].append({"kind": "other", "start": start, "end": start})
            else:
                self.collect(stmt, MODULE_SCOPE)
                kind = "main" if main else "other"
                if isinstance(stmt, ast.Expr) and isinstance(getattr(stmt, "value", None), ast.Constant):
                    kind = "docstring"
                elif isinstance(stmt, (ast.Pass,)):
                    kind = "docstring"
                self.facts["module_lines"].append({"kind": kind, "start": start, "end": end})


_FALLBACK_IMPORT = re.compile(r"^[ \t]*(?:from[ \t]+(\.*[\w.]*)[ \t]+import[ \t]+([\w*, ()\t]+)|import[ \t]+([\w., \t]+))", re.M)
_FALLBACK_DEF = re.compile(r"^(?:async[ \t]+)?(def|class)[ \t]+([A-Za-z_]\w*)", re.M)


def _fallback(rel, text, facts, error):
    facts["parse"] = {"ok": False, "mode": "fallback", "error": error}
    for m in _FALLBACK_IMPORT.finditer(text):
        line = text.count("\n", 0, m.start()) + 1
        if m.group(3):
            for part in m.group(3).split(","):
                name = part.strip().split()[0] if part.strip() else ""
                if re.fullmatch(r"[\w.]+", name or ""):
                    facts["imports"].append({"kind": "import", "module": name, "level": 0, "names": None,
                                             "bind": name.split(".")[0], "line": line, "scope": MODULE_SCOPE,
                                             "type_only": False, "dynamic": False, "conditional": False,
                                             "fallback": True})
        else:
            mod = m.group(1) or ""
            level = len(mod) - len(mod.lstrip("."))
            names = [n.strip().split()[0] for n in m.group(2).replace("(", " ").replace(")", " ").split(",") if n.strip()]
            facts["imports"].append({"kind": "from", "module": mod.lstrip("."), "level": level,
                                     "names": [[n, n] for n in names if re.fullmatch(r"\w+|\*", n)], "bind": None,
                                     "line": line, "scope": MODULE_SCOPE, "type_only": False, "dynamic": False,
                                     "conditional": False, "fallback": True})
    defs = [(text.count("\n", 0, m.start()) + 1, m.group(1), m.group(2)) for m in _FALLBACK_DEF.finditer(text)]
    total = text.count("\n") + 1
    for idx, (line, kind, name) in enumerate(defs):
        end = defs[idx + 1][0] - 1 if idx + 1 < len(defs) else total
        facts["symbols"].append({"name": name, "kind": "function" if kind == "def" else "class", "start": line,
                                 "end": end, "parent": None, "exported": not name.startswith("_"),
                                 "hash": None, "approximate": True})


def is_test_path(rel: str) -> bool:
    name = rel.split("/")[-1]
    if name == "conftest.py" or name.startswith("test_") or name.endswith("_test.py") or name == "tests.py":
        return True
    parts = rel.split("/")[:-1]
    return any(p in ("tests", "test", "testing") for p in parts) and name.endswith(".py") and name != "__init__.py"


def extract(rel: str, text: str) -> dict:
    is_test = is_test_path(rel)
    lines = text.split("\n")
    col = _Collector(rel, lines, is_test)
    try:
        tree = ast.parse(text, filename=rel)
    except (SyntaxError, ValueError, RecursionError, MemoryError, OverflowError) as exc:
        _fallback(rel, text, col.facts, type(exc).__name__ + ": " + str(exc)[:160])
        return col.facts
    try:
        col.module(tree)
    except (RecursionError, MemoryError) as exc:
        facts = col.facts
        facts["parse"] = {"ok": False, "mode": "partial", "error": type(exc).__name__}
        return facts
    return col.facts
