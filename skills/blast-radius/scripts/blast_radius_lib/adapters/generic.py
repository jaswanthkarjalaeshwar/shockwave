"""Generic adapters: manifests, TypeScript config, configuration files, SQL DDL, Prisma
schemas, Dockerfiles, GitHub workflows and .env templates. Data is parsed, never executed."""

from __future__ import annotations

import json
import re

from ..util import load_json_bounded, sha256_text

ADAPTER_VERSION = "gen-1"

try:  # Python 3.11+
    import tomllib as _toml  # type: ignore
except ImportError:  # pragma: no cover - exercised on 3.10 only
    _toml = None

_REQ_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._\-]*)\s*(\[[^\]]*\])?\s*(.*)$")
_PEP508_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._\-]*)")


def normalize_pypi(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _line_of(text: str, needle: str, start: int = 0):
    idx = text.find(needle, start)
    if idx < 0:
        return None, start
    return text.count("\n", 0, idx) + 1, idx


def _value_sig(value):
    try:
        dumped = json.dumps(value, sort_keys=True, ensure_ascii=True, default=str)
    except (TypeError, ValueError, RecursionError):
        dumped = repr(type(value))
    return {"type": type(value).__name__, "hash": sha256_text(dumped)[:12]}


_SENSITIVE_KEY = re.compile(r"(?i)(password|passwd|pwd|passphrase|secret|token|api[_\-]?key|apikey|access[_\-]?key|"
                            r"private[_\-]?key|credential|signing|encryption)")


def _safe_sig(key, value):
    """Value signature for change detection; sensitive keys keep only the type (no hash of the secret)."""
    sig = _value_sig(value)
    if _SENSITIVE_KEY.search(key.split(".")[-1]):
        sig["hash"] = None
        sig["sensitive"] = True
    return sig


def flatten_keys(obj, text=None, max_keys=500, max_depth=6):
    out = []
    stack = [("", obj, 0, 0)]
    while stack and len(out) < max_keys:
        prefix, cur, depth, pos = stack.pop()
        if isinstance(cur, dict) and depth < max_depth:
            items = list(cur.items())
            for key, value in reversed(items):
                k = str(key)
                full = prefix + "." + k if prefix else k
                line = None
                npos = pos
                if text is not None:
                    line, npos = _line_of(text, '"%s"' % k.replace('"', '\\"'), pos)
                    if line is None:
                        line, npos = _line_of(text, k, pos)
                if isinstance(value, dict) and value:
                    stack.append((full, value, depth + 1, npos))
                out.append(dict(key=full, line=line or 1, leaf=not (isinstance(value, dict) and value), **_safe_sig(full, value)))
        if len(out) >= max_keys:
            break
    return sorted(out, key=lambda x: x["key"])


# ------------------------------------------------------------------ package.json

def _package_json(rel, text):
    data = load_json_bounded(text)
    facts = {"lang": "package_json", "adapter": ADAPTER_VERSION, "deps": [], "package": {}}
    if not isinstance(data, dict):
        facts["parse"] = {"ok": False, "mode": "json", "error": "invalid JSON"}
        return facts
    facts["parse"] = {"ok": True, "mode": "json", "error": None}
    pkg = facts["package"]
    for key in ("name", "version", "main", "module", "types", "typings", "type", "browser"):
        if isinstance(data.get(key), str):
            pkg[key] = data[key][:300]
    pkg["private"] = bool(data.get("private", False))
    exports = data.get("exports")
    if isinstance(exports, (str, dict)):
        pkg["exports"] = exports if len(json.dumps(exports)) < 20000 else None
    ws = data.get("workspaces")
    if isinstance(ws, dict):
        ws = ws.get("packages")
    if isinstance(ws, list):
        pkg["workspaces"] = [w for w in ws if isinstance(w, str)][:200]
    bins = data.get("bin")
    if isinstance(bins, str):
        pkg["bin"] = [bins]
    elif isinstance(bins, dict):
        pkg["bin"] = [v for v in bins.values() if isinstance(v, str)][:50]
    names = set()
    pos = 0
    for group in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        deps = data.get(group)
        if not isinstance(deps, dict):
            continue
        gline, gpos = _line_of(text, '"%s"' % group, 0)
        for name, spec in sorted(deps.items()):
            if not isinstance(name, str):
                continue
            line, _ = _line_of(text, '"%s"' % name, gpos if gline else pos)
            facts["deps"].append({"ecosystem": "npm", "name": name[:214], "spec": str(spec)[:200], "group": group,
                                  "line": line or 1})
            names.add(name)
    pkg["has_next"] = "next" in names
    runner = None
    for cand in ("vitest", "jest", "mocha", "@playwright/test", "ava"):
        if cand in names:
            runner = cand
            break
    pkg["test_runner"] = runner
    return facts


def _tsconfig(rel, text):
    data = load_json_bounded(text, jsonc=True)
    facts = {"lang": "tsconfig", "adapter": ADAPTER_VERSION, "tsconfig": {}}
    if not isinstance(data, dict):
        facts["parse"] = {"ok": False, "mode": "jsonc", "error": "invalid JSONC"}
        return facts
    facts["parse"] = {"ok": True, "mode": "jsonc", "error": None}
    ext = data.get("extends")
    if isinstance(ext, str):
        ext = [ext]
    co = data.get("compilerOptions") if isinstance(data.get("compilerOptions"), dict) else {}
    paths = co.get("paths") if isinstance(co.get("paths"), dict) else None
    facts["tsconfig"] = {
        "extends": [e for e in (ext or []) if isinstance(e, str)][:10],
        "baseUrl": co.get("baseUrl") if isinstance(co.get("baseUrl"), str) else None,
        "paths": {k: [t for t in v if isinstance(t, str)][:10] for k, v in (paths or {}).items()
                  if isinstance(k, str) and isinstance(v, list)} if paths is not None else None,
        "rootDirs": [r for r in co.get("rootDirs", []) if isinstance(r, str)] if isinstance(co.get("rootDirs"), list) else None,
    }
    return facts


# ------------------------------------------------------------------ python manifests

def _requirements(rel, text):
    facts = {"lang": "requirements", "adapter": ADAPTER_VERSION, "deps": [], "includes": [],
             "parse": {"ok": True, "mode": "lines", "error": None}}
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.split(" #")[0].strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("-r ", "--requirement ", "-c ", "--constraint ")):
            facts["includes"].append({"path": line.split(None, 1)[1].strip(), "line": lineno})
            continue
        if line.startswith("-") or "://" in line:
            continue
        m = _REQ_LINE.match(line)
        if m:
            facts["deps"].append({"ecosystem": "pypi", "name": normalize_pypi(m.group(1)), "spec": (m.group(3) or "").strip()[:200],
                                  "group": "requirements", "line": lineno})
    return facts


def _toml_fallback(text):
    """Very small TOML subset for Python 3.10: [project] name and dependency arrays."""
    data = {"project": {}}
    section = None
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("[") and line.endswith("]"):
            section = line.strip("[]").strip()
            i += 1
            continue
        m = re.match(r'^([A-Za-z0-9_\-]+)\s*=\s*(.*)$', line)
        if m and section in ("project", "tool.poetry"):
            key, value = m.group(1), m.group(2)
            if value.startswith("[") and "]" not in value:
                buf = [value]
                while i + 1 < len(lines) and "]" not in lines[i]:
                    i += 1
                    buf.append(lines[i])
                value = " ".join(buf)
            if key == "name":
                sm = re.match(r'^["\']([^"\']+)["\']', value)
                if sm:
                    data.setdefault(section, {})["name"] = sm.group(1)
            elif key == "dependencies" and section == "project":
                data["project"]["dependencies"] = re.findall(r'["\']([^"\']+)["\']', value)
        elif m and section == "tool.poetry.dependencies":
            data.setdefault("tool.poetry.dependencies", {})[m.group(1)] = m.group(2)
        i += 1
    return data


def _pyproject(rel, text):
    facts = {"lang": "pyproject", "adapter": ADAPTER_VERSION, "deps": [], "package": {}}
    data = None
    mode = "toml"
    if _toml is not None:
        try:
            data = _toml.loads(text)
        except (ValueError, RecursionError, MemoryError):
            data = None
    if data is None:
        data = _toml_fallback(text)
        mode = "toml_fallback"
    facts["parse"] = {"ok": True, "mode": mode, "error": None}
    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    poetry = {}
    tool = data.get("tool")
    if isinstance(tool, dict) and isinstance(tool.get("poetry"), dict):
        poetry = tool["poetry"]
    elif isinstance(data.get("tool.poetry"), dict):
        poetry = data["tool.poetry"]
    name = project.get("name") or poetry.get("name")
    if isinstance(name, str):
        facts["package"] = {"name": name[:200], "published": True}
    tool_tbl = data.get("tool") if isinstance(data.get("tool"), dict) else {}
    facts["pytest_configured"] = bool(tool_tbl.get("pytest")) or "[tool.pytest" in text
    deps = project.get("dependencies") if isinstance(project.get("dependencies"), list) else []
    opt = project.get("optional-dependencies") if isinstance(project.get("optional-dependencies"), dict) else {}
    entries = [(d, "dependencies") for d in deps] + [(d, "optional:" + g) for g, ds in opt.items() if isinstance(ds, list) for d in ds]
    for dep, group in entries:
        if not isinstance(dep, str):
            continue
        m = _PEP508_NAME.match(dep)
        if m:
            line, _ = _line_of(text, dep[:40])
            facts["deps"].append({"ecosystem": "pypi", "name": normalize_pypi(m.group(1)), "spec": dep[len(m.group(1)):].strip()[:200],
                                  "group": group, "line": line or 1})
    pdeps = poetry.get("dependencies") if isinstance(poetry.get("dependencies"), dict) else data.get("tool.poetry.dependencies", {})
    if isinstance(pdeps, dict):
        for dname, spec in pdeps.items():
            if dname.lower() == "python":
                continue
            line, _ = _line_of(text, dname)
            facts["deps"].append({"ecosystem": "pypi", "name": normalize_pypi(dname), "spec": str(spec)[:200],
                                  "group": "poetry", "line": line or 1})
    return facts


def _pnpm_workspace(rel, text):
    pkgs = []
    in_packages = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.strip().startswith("#"):
            continue
        if re.match(r"^packages\s*:", line):
            in_packages = True
            inline = line.split(":", 1)[1].strip()
            if inline.startswith("["):
                pkgs.extend(x.strip().strip("'\"") for x in inline.strip("[]").split(",") if x.strip())
                in_packages = False
            continue
        if in_packages:
            m = re.match(r"^\s+-\s*['\"]?([^'\"#]+?)['\"]?\s*(#.*)?$", line)
            if m:
                pkgs.append(m.group(1).strip())
            elif not line.startswith(" "):
                in_packages = False
    return {"lang": "pnpm_workspace", "adapter": ADAPTER_VERSION, "package": {"workspaces": pkgs[:200]},
            "parse": {"ok": True, "mode": "lines", "error": None}}


# ------------------------------------------------------------------ config files

def _json_config(rel, text):
    data = load_json_bounded(text, jsonc=rel.endswith(".jsonc"))
    if data is None:
        return {"lang": "json", "adapter": ADAPTER_VERSION, "config_keys": [],
                "parse": {"ok": False, "mode": "json", "error": "invalid JSON"}}
    keys = flatten_keys(data, text) if isinstance(data, dict) else []
    return {"lang": "json", "adapter": ADAPTER_VERSION, "config_keys": keys,
            "parse": {"ok": True, "mode": "json", "error": None}}


def _toml_config(rel, text):
    if _toml is None:
        return {"lang": "toml", "adapter": ADAPTER_VERSION, "config_keys": [],
                "parse": {"ok": False, "mode": "unsupported", "error": "tomllib unavailable (Python 3.10)"}}
    try:
        data = _toml.loads(text)
    except (ValueError, RecursionError, MemoryError):
        return {"lang": "toml", "adapter": ADAPTER_VERSION, "config_keys": [],
                "parse": {"ok": False, "mode": "toml", "error": "invalid TOML"}}
    keys = flatten_keys(data)
    for k in keys:
        seg = k["key"].split(".")[-1]
        line, _ = _line_of(text, seg)
        k["line"] = line or 1
    return {"lang": "toml", "adapter": ADAPTER_VERSION, "config_keys": keys,
            "parse": {"ok": True, "mode": "toml", "error": None}}


def _ini_config(rel, text):
    keys = []
    section = None
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        m = re.match(r"^\[([^\]]+)\]$", line)
        if m:
            section = m.group(1).strip()
            continue
        m = re.match(r"^([^=:\s][^=:]*?)\s*[=:]\s*(.*)$", line)
        if m:
            key = (section + "." if section else "") + m.group(1).strip()
            sensitive = bool(_SENSITIVE_KEY.search(m.group(1)))
            keys.append({"key": key, "line": lineno, "leaf": True, "type": "str",
                         "hash": None if sensitive else sha256_text(m.group(2))[:12]})
    return {"lang": "ini", "adapter": ADAPTER_VERSION, "config_keys": keys[:500],
            "parse": {"ok": True, "mode": "lines", "error": None}}


def _env_template(rel, text):
    defs = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", raw)
        if m:
            defs.append({"name": m.group(1), "line": lineno})
    return {"lang": "env_template", "adapter": ADAPTER_VERSION, "env_defs": defs[:1000],
            "parse": {"ok": True, "mode": "lines", "error": None}}


# ------------------------------------------------------------------ SQL / Prisma

def _strip_sql_comments(text):
    out = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    return re.sub(r"--[^\n]*", "", out)


def _ident(raw):
    return raw.strip().strip('`"[]').lower()


def parse_column(part):
    toks = part.strip().split()
    if not toks:
        return None
    if toks[0].upper() in ("CONSTRAINT", "PRIMARY", "FOREIGN", "UNIQUE", "CHECK", "INDEX", "KEY", "EXCLUDE"):
        return None
    up = part.upper()
    return {"name": _ident(toks[0]), "type": toks[1].lower()[:60] if len(toks) > 1 else None,
            "not_null": "NOT NULL" in up or "PRIMARY KEY" in up, "default": " DEFAULT " in " " + up + " "}


def _split_commas(text):
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append("".join(cur))
    return parts


_NAME = r"([`\"\[]?[A-Za-z_][\w$]*[`\"\]]?(?:\.[`\"\[]?[A-Za-z_][\w$]*[`\"\]]?)?)"


def parse_sql(text, max_statements=5000):
    clean = _strip_sql_comments(text)
    ddl = []
    pos = 0
    for raw in clean.split(";")[:max_statements]:
        offset = pos + (len(raw) - len(raw.lstrip()))
        start_line = clean.count("\n", 0, offset) + 1
        pos += len(raw) + 1
        stmt = " ".join(raw.split())
        if not stmt:
            continue
        up = stmt.upper()
        m = re.match(r"^CREATE (?:OR REPLACE )?(?:GLOBAL |LOCAL )?(?:TEMP |TEMPORARY |UNLOGGED )?TABLE (?:IF NOT EXISTS )?" + _NAME + r"\s*\((.*)\)", stmt, re.I | re.S)
        if m:
            cols = [c for c in (parse_column(p) for p in _split_commas(m.group(2))) if c]
            ddl.append({"op": "create_table", "table": _ident(m.group(1)), "line": start_line, "columns": cols})
            continue
        m = re.match(r"^ALTER TABLE (?:IF EXISTS )?(?:ONLY )?" + _NAME + r"\s+(.*)$", stmt, re.I | re.S)
        if m:
            table = _ident(m.group(1))
            changes = []
            for action in _split_commas(m.group(2)):
                a = action.strip()
                au = a.upper()
                am = re.match(r"^ADD (?:COLUMN )?(?:IF NOT EXISTS )?(.+)$", a, re.I)
                if au.startswith("ADD CONSTRAINT") or au.startswith("ADD PRIMARY") or au.startswith("ADD FOREIGN") or au.startswith("ADD UNIQUE"):
                    changes.append({"action": "add_constraint", "column": None, "detail": a[:120]})
                elif am:
                    col = parse_column(am.group(1))
                    if col:
                        changes.append({"action": "add_column", "column": col["name"], "not_null": col["not_null"],
                                        "default": col["default"], "detail": a[:120]})
                elif re.match(r"^DROP (?:COLUMN )?(?:IF EXISTS )?", a, re.I) and not au.startswith("DROP CONSTRAINT") and not au.startswith("DROP DEFAULT"):
                    dm = re.match(r"^DROP (?:COLUMN )?(?:IF EXISTS )?" + _NAME, a, re.I)
                    changes.append({"action": "drop_column", "column": _ident(dm.group(1)) if dm else None, "detail": a[:120]})
                elif au.startswith("DROP CONSTRAINT"):
                    changes.append({"action": "drop_constraint", "column": None, "detail": a[:120]})
                elif re.match(r"^RENAME (?:COLUMN )?" + _NAME + r" TO " + _NAME, a, re.I) and not au.startswith("RENAME TO"):
                    rm = re.match(r"^RENAME (?:COLUMN )?" + _NAME + r" TO " + _NAME, a, re.I)
                    changes.append({"action": "rename_column", "column": _ident(rm.group(1)), "to": _ident(rm.group(2)), "detail": a[:120]})
                elif au.startswith("RENAME TO"):
                    changes.append({"action": "rename_table", "column": None, "to": _ident(a[9:]), "detail": a[:120]})
                elif re.match(r"^(ALTER|MODIFY|CHANGE) (?:COLUMN )?", a, re.I):
                    cm = re.match(r"^(?:ALTER|MODIFY|CHANGE) (?:COLUMN )?" + _NAME + r"\s*(.*)$", a, re.I)
                    changes.append({"action": "alter_column", "column": _ident(cm.group(1)) if cm else None,
                                    "not_null": "SET NOT NULL" in au, "detail": a[:120]})
                else:
                    changes.append({"action": "other", "column": None, "detail": a[:120]})
            ddl.append({"op": "alter_table", "table": table, "line": start_line, "changes": changes})
            continue
        m = re.match(r"^DROP TABLE (?:IF EXISTS )?(.+?)(?: CASCADE| RESTRICT)?$", stmt, re.I)
        if m:
            for name in m.group(1).split(","):
                ddl.append({"op": "drop_table", "table": _ident(name), "line": start_line})
            continue
        m = re.match(r"^TRUNCATE (?:TABLE )?" + _NAME, stmt, re.I)
        if m:
            ddl.append({"op": "truncate", "table": _ident(m.group(1)), "line": start_line})
            continue
        m = re.match(r"^CREATE (?:UNIQUE )?INDEX .*? ON (?:ONLY )?" + _NAME, stmt, re.I)
        if m:
            ddl.append({"op": "create_index", "table": _ident(m.group(1)), "line": start_line})
            continue
        m = re.match(r"^DROP INDEX", up)
        if m:
            ddl.append({"op": "drop_index", "table": None, "line": start_line})
            continue
        m = re.match(r"^CREATE (?:OR REPLACE )?(?:MATERIALIZED )?VIEW (?:IF NOT EXISTS )?" + _NAME, stmt, re.I)
        if m:
            ddl.append({"op": "create_view", "table": _ident(m.group(1)), "line": start_line})
            continue
        m = re.match(r"^(INSERT INTO|UPDATE|DELETE FROM) " + _NAME, stmt, re.I)
        if m:
            ddl.append({"op": "data_" + m.group(1).split()[0].lower(), "table": _ident(m.group(2)), "line": start_line})
    return ddl


def _sql(rel, text):
    return {"lang": "sql", "adapter": ADAPTER_VERSION, "ddl": parse_sql(text),
            "parse": {"ok": True, "mode": "regex", "error": None}}


def _prisma(rel, text):
    models = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r"^\s*model\s+([A-Za-z_]\w*)\s*\{", lines[i])
        if m:
            name = m.group(1)
            start = i + 1
            fields = []
            table = None
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("}"):
                ln = lines[i].strip()
                mm = re.match(r'^@@map\(\s*"([^"]+)"', ln)
                if mm:
                    table = mm.group(1)
                fm = re.match(r"^([A-Za-z_]\w*)\s+([A-Za-z_]\w*)(\[\])?(\?)?\s*(.*)$", ln)
                if fm and not ln.startswith("@@"):
                    fields.append({"name": fm.group(1), "type": fm.group(2) + (fm.group(3) or ""),
                                   "optional": bool(fm.group(4)), "default": "@default" in fm.group(5)})
                i += 1
            models.append({"name": name, "table": (table or name).lower(), "line": start, "end": i + 1, "fields": fields})
        i += 1
    return {"lang": "prisma", "adapter": ADAPTER_VERSION, "models": models,
            "parse": {"ok": True, "mode": "lines", "error": None}}


# ------------------------------------------------------------------ deploy artifacts

def _dockerfile(rel, text):
    refs = []
    images = []
    logical = []
    buf, start = "", None
    for lineno, raw in enumerate(text.splitlines(), start=1):
        if start is None:
            start = lineno
        line = raw.rstrip()
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        buf += line
        logical.append((start, buf.strip()))
        buf, start = "", None
    for lineno, line in logical:
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        instr = parts[0].upper()
        rest = parts[1] if len(parts) > 1 else ""
        if instr == "FROM":
            img = rest.split()[0] if rest.split() else ""
            if img:
                images.append({"image": img[:200], "line": lineno})
        elif instr in ("COPY", "ADD"):
            if "--from=" in rest:
                continue
            args = rest.strip()
            if args.startswith("["):
                try:
                    items = json.loads(args)
                except ValueError:
                    items = []
            else:
                items = [a for a in args.split() if not a.startswith("--")]
            for src in items[:-1]:
                if isinstance(src, str) and "://" not in src:
                    refs.append({"path": src, "line": lineno, "rule": "dockerfile_" + instr.lower()})
        elif instr in ("CMD", "ENTRYPOINT", "RUN"):
            if rest.strip().startswith("["):
                try:
                    items = json.loads(rest.strip())
                    if isinstance(items, list):
                        rest = " ".join(str(x) for x in items)
                except ValueError:
                    pass
            for token in re.findall(r"[A-Za-z0-9_./\-]+", rest):
                if "/" in token or re.search(r"\.(py|js|mjs|cjs|ts|sh)$", token):
                    refs.append({"path": token, "line": lineno, "rule": "dockerfile_" + instr.lower(), "candidate": True})
            m = re.search(r"python[0-9.]*\s+-m\s+([A-Za-z_][\w.]*)", rest)
            if m:
                refs.append({"module": m.group(1), "line": lineno, "rule": "dockerfile_python_module", "candidate": True})
    return {"lang": "dockerfile", "adapter": ADAPTER_VERSION, "deploy_refs": refs[:500], "images": images[:20],
            "parse": {"ok": True, "mode": "lines", "error": None}}


def _workflow(rel, text):
    refs = []
    filters = []
    lines = text.splitlines()
    i = 0
    in_paths = None
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        indent = len(raw) - len(raw.lstrip())
        m = re.match(r"^(\s*)(?:-\s*)?run\s*:\s*(.*)$", raw)
        if m:
            value = m.group(2).strip()
            block = []
            if value in ("|", ">", "|-", ">-", "|+", ">+"):
                base = len(m.group(1))
                j = i + 1
                while j < len(lines) and (not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip()) > base):
                    block.append((j + 1, lines[j]))
                    j += 1
                i = j
            else:
                block.append((i + 1, value))
                i += 1
            for lineno, content in block:
                for token in re.findall(r"[A-Za-z0-9_./\-]+", content):
                    if "/" in token or re.search(r"\.(py|js|mjs|cjs|ts|sh|ps1)$", token):
                        refs.append({"path": token.lstrip("./") if token.startswith("./") else token, "line": lineno,
                                     "rule": "workflow_run", "candidate": True})
            continue
        m = re.match(r"^\s*(?:-\s*)?uses\s*:\s*['\"]?(\./[^'\"\s]+)", raw)
        if m:
            refs.append({"path": m.group(1)[2:], "line": i + 1, "rule": "workflow_local_action", "candidate": True})
        m = re.match(r"^(\s*)(paths|paths-ignore)\s*:\s*(.*)$", raw)
        if m:
            in_paths = (len(m.group(1)), m.group(2))
            inline = m.group(3).strip()
            if inline.startswith("["):
                for p in inline.strip("[]").split(","):
                    if p.strip():
                        filters.append({"pattern": p.strip().strip("'\""), "kind": m.group(2), "line": i + 1})
                in_paths = None
            i += 1
            continue
        if in_paths is not None:
            pm = re.match(r"^\s*-\s*['\"]?([^'\"#]+?)['\"]?\s*(#.*)?$", raw)
            if pm and indent > in_paths[0]:
                filters.append({"pattern": pm.group(1).strip(), "kind": in_paths[1], "line": i + 1})
            elif stripped:
                in_paths = None
        i += 1
    return {"lang": "workflow", "adapter": ADAPTER_VERSION, "deploy_refs": refs[:500], "path_filters": filters[:200],
            "parse": {"ok": True, "mode": "lines", "error": None}}


_SKIP_JSON = re.compile(r"(^|/)(package-lock\.json|npm-shrinkwrap\.json|composer\.lock|.*\.lock\.json|\.eslintrc(\.json)?|"
                        r"\.prettierrc(\.json)?|renovate\.json|lerna\.json|.*\.schema\.json|.*\.map|.*\.min\.json|"
                        r"\.babelrc|babel\.config\.json|turbo\.json|nx\.json|project\.json|\.vscode/.*|angular\.json)$")


def classify(rel: str):
    """Return the generic adapter kind for a path, or None."""
    name = rel.split("/")[-1]
    lower = name.lower()
    if lower == "package.json":
        return "package_json"
    if re.fullmatch(r"(tsconfig.*|jsconfig.*)\.json", lower):
        return "tsconfig"
    if lower == "pyproject.toml":
        return "pyproject"
    if re.fullmatch(r"requirements.*\.(txt|in)", lower) or (rel.startswith("requirements/") and lower.endswith(".txt")):
        return "requirements"
    if lower == "pnpm-workspace.yaml" or lower == "pnpm-workspace.yml":
        return "pnpm_workspace"
    if lower.startswith(".env") or lower.endswith(".env.example"):
        return "env_template"
    if lower.endswith(".sql"):
        return "sql"
    if lower.endswith(".prisma"):
        return "prisma"
    if lower == "dockerfile" or lower.startswith("dockerfile.") or lower.endswith(".dockerfile") or lower == "containerfile":
        return "dockerfile"
    if rel.startswith(".github/workflows/") and lower.endswith((".yml", ".yaml")):
        return "workflow"
    if lower.endswith((".json", ".jsonc")) and not _SKIP_JSON.search(rel):
        return "json"
    if lower.endswith(".toml") and lower not in ("cargo.lock",):
        return "toml"
    if lower.endswith(".ini") or lower == "setup.cfg":
        return "ini"
    return None


_HANDLERS = {
    "package_json": _package_json, "tsconfig": _tsconfig, "pyproject": _pyproject, "requirements": _requirements,
    "pnpm_workspace": _pnpm_workspace, "env_template": _env_template, "sql": _sql, "prisma": _prisma,
    "dockerfile": _dockerfile, "workflow": _workflow, "json": _json_config, "toml": _toml_config, "ini": _ini_config,
}


def extract(kind: str, rel: str, text: str) -> dict:
    return _HANDLERS[kind](rel, text)
