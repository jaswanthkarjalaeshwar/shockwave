"""JavaScript/TypeScript adapter: a small tokenizer plus statement-level fact extraction.

The tokenizer skips comments and understands strings, template literals (with nested
expressions) and regex literals, so import-like text inside them is never mistaken for
code. Extraction is heuristic but deterministic: ES module imports/exports, CommonJS
require/exports, dynamic import(), jest.mock/vi.mock, top-level declarations with line
ranges, exported function parameter text, TS interface/type fields, Express-style and
NestJS routes, HTTP client calls, process.env/import.meta.env, SQL and Prisma usage,
configuration lookups and test cases.
"""

from __future__ import annotations

import re

from ..sanitize import redact
from ..util import sha256_text
from .python_ast import sql_tables

ADAPTER_VERSION = "js-1"
MODULE_SCOPE = "<module>"

_ID_RE = re.compile(r"[A-Za-z_$\u0080-￿][\w$\u0080-￿]*")
_NUM_RE = re.compile(r"(?:0[xXbBoO][0-9a-fA-F_]+|(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:[eE][+-]?\d+)?)n?")
_PUNCT_RE = re.compile(
    r">>>=|\.\.\.|===|!==|\*\*=|<<=|>>=|>>>|\?\?=|&&=|\|\|=|=>|==|!=|<=|>=|&&|\|\||\?\?|\?\.(?!\d)|\+\+|--|"
    r"\+=|-=|\*=|%=|&=|\|=|\^=|<<|>>|\*\*|[{}()\[\];,<>+\-*%&|^!~?:=.@#]")
_WS = " \t\r\f\v ﻿  "

_KW_BEFORE_EXPR = {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case", "do",
                   "else", "yield", "await", "default", "extends"}
_RESERVED = {
    "break", "case", "catch", "class", "const", "continue", "debugger", "default", "delete", "do", "else", "export",
    "extends", "finally", "for", "function", "if", "import", "in", "instanceof", "let", "new", "return", "super",
    "switch", "this", "throw", "try", "typeof", "var", "void", "while", "with", "yield", "await", "async", "static",
    "true", "false", "null", "undefined", "of", "as", "from", "get", "set", "interface", "type", "enum", "implements",
    "private", "protected", "public", "readonly", "declare", "abstract", "namespace", "module", "keyof", "infer",
    "satisfies", "is", "asserts", "unique", "override", "accessor", "any", "unknown", "never", "string", "number",
    "boolean", "object", "symbol", "bigint", "arguments", "require", "exports",
}
_CONT_PREV = {"=", "+", "-", "*", "/", "%", ",", "(", "[", "{", ".", "?.", "?", ":", "&&", "||", "??", "=>", "!", "~",
              "&", "|", "^", "<", ">", "<=", ">=", "==", "===", "!=", "!==", "+=", "-=", "*=", "/=", "%=", "**", "**=",
              "<<", ">>", ">>>", "&=", "|=", "^=", "??=", "&&=", "||=", "...", "@"}
_CONT_PREV_KW = {"extends", "implements", "new", "typeof", "instanceof", "in", "of", "await", "yield", "as",
                 "satisfies", "keyof", "import", "export", "case", "void", "delete", "throw", "else", "from"}
_CONT_NEXT = {".", "?.", "?", ":", ")", "]", "}", ",", "=>", "=", "+", "-", "*", "/", "%", "&&", "||", "??", "==",
              "===", "!=", "!==", "<", ">", "<=", ">=", "|", "&", "^", "**", "(", "[", "+=", "-=", "*=", "/="}
_CONT_NEXT_KW = {"extends", "implements", "from", "as", "satisfies", "in", "of", "instanceof"}
_BLOCK_KW = {"function", "class", "interface", "enum", "namespace", "module", "if", "for", "while", "switch", "try",
             "do", "with"}
_MODIFIERS = {"export", "default", "declare", "abstract", "async", "public", "private", "protected", "readonly"}
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head"}
_SERVER_FACTORIES = {"express", "Router", "fastify", "Hono", "Koa", "createServer", "polka", "restify"}
_CLIENT_NAMES = {"axios", "http", "https", "ky", "got", "superagent", "request", "api", "apiClient", "client",
                 "$http", "fetcher", "httpClient", "ofetch", "$fetch", "agent", "supertest"}
_CONFIG_BASE = re.compile(r"(?i)(conf|config|settings|cfg|options)$")
_PRISMA_OPS = {"findMany", "findUnique", "findFirst", "findUniqueOrThrow", "findFirstOrThrow", "create", "createMany",
               "update", "updateMany", "upsert", "delete", "deleteMany", "count", "aggregate", "groupBy"}
_NEST_METHODS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Patch": "PATCH", "Delete": "DELETE", "All": "ANY",
                 "Options": "OPTIONS", "Head": "HEAD"}


# =============================================================================== tokenizer

def _regex_allowed(toks):
    if not toks:
        return True
    k, v, _ = toks[-1]
    if k == "p":
        return v not in (")", "]", "++", "--", "<")
    if k == "id":
        return v in _KW_BEFORE_EXPR
    return False


def _scan_regex(src, i, n):
    j = i + 1
    in_class = False
    while j < n:
        c = src[j]
        if c == "\n":
            return -1
        if c == "\\":
            j += 2
            continue
        if in_class:
            if c == "]":
                in_class = False
        elif c == "[":
            in_class = True
        elif c == "/":
            j += 1
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            return j
        j += 1
    return -1


def _scan_string(src, i, n, quote):
    j = i + 1
    buf = []
    while j < n:
        c = src[j]
        if c == "\\" and j + 1 < n:
            nxt = src[j + 1]
            if nxt == "\n":
                j += 2
                continue
            buf.append(nxt if nxt in "'\"`\\/" else "\\" + nxt)
            j += 2
            continue
        if c == quote:
            return j + 1, "".join(buf)
        if c == "\n":
            return j, "".join(buf)
        buf.append(c)
        j += 1
    return n, "".join(buf)


def _scan_template_chunk(src, i, n):
    """Scan template text from i. Returns (end_index, text, newlines, state) with state end|expr|eof."""
    buf = []
    nl = 0
    j = i
    while j < n:
        c = src[j]
        if c == "\\" and j + 1 < n:
            if src[j + 1] == "\n":
                nl += 1
            buf.append(src[j + 1])
            j += 2
            continue
        if c == "`":
            return j + 1, "".join(buf), nl, "end"
        if c == "$" and j + 1 < n and src[j + 1] == "{":
            return j + 2, "".join(buf), nl, "expr"
        if c == "\n":
            nl += 1
        buf.append(c)
        j += 1
    return n, "".join(buf), nl, "eof"


def tokenize(src: str, max_tokens: int = 3_000_000):
    """Tokens as (kind, value, line); kinds: id, num, str, tpl, re, p. Returns (tokens, truncated)."""
    toks = []
    append = toks.append
    i, n, line = 0, len(src), 1
    depth = 0
    tpl_stack = []  # [token_index, parts, depth_at_expr, start_line]
    while i < n:
        if len(toks) > max_tokens:
            return toks, True
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c in _WS:
            i += 1
            while i < n and src[i] in _WS:
                i += 1
            continue
        if c == "/":
            nx = src[i + 1] if i + 1 < n else ""
            if nx == "/":
                j = src.find("\n", i)
                i = n if j < 0 else j
                continue
            if nx == "*":
                j = src.find("*/", i + 2)
                end = n if j < 0 else j + 2
                line += src.count("\n", i, end)
                i = end
                continue
            if _regex_allowed(toks):
                j = _scan_regex(src, i, n)
                if j > 0:
                    append(("re", src[i:j], line))
                    i = j
                    continue
            if nx == "=":
                append(("p", "/=", line))
                i += 2
            else:
                append(("p", "/", line))
                i += 1
            continue
        if c == '"' or c == "'":
            j, val = _scan_string(src, i, n, c)
            append(("str", val, line))
            i = j
            continue
        if c == "`":
            idx = len(toks)
            append(("tpl", None, line))
            j, text, nl, state = _scan_template_chunk(src, i + 1, n)
            start_line = line
            line += nl
            i = j
            if state == "expr":
                tpl_stack.append([idx, [text], depth, start_line])
            else:
                toks[idx] = ("tpl", text, start_line)
            continue
        if c == "}" and tpl_stack and depth == tpl_stack[-1][2]:
            entry = tpl_stack[-1]
            j, text, nl, state = _scan_template_chunk(src, i + 1, n)
            line += nl
            i = j
            entry[1].append("{}")
            entry[1].append(text)
            if state != "expr":
                toks[entry[0]] = ("tpl", "".join(entry[1]), entry[3])
                tpl_stack.pop()
            continue
        if c == "{":
            depth += 1
            append(("p", "{", line))
            i += 1
            continue
        if c == "}":
            depth -= 1
            append(("p", "}", line))
            i += 1
            continue
        if c.isalpha() or c in "_$" or ord(c) > 127:
            m = _ID_RE.match(src, i)
            if m:
                append(("id", m.group(0), line))
                i = m.end()
                continue
        if c.isdigit() or (c == "." and i + 1 < n and src[i + 1].isdigit()):
            m = _NUM_RE.match(src, i)
            if m and m.end() > i:
                append(("num", m.group(0), line))
                i = m.end()
                continue
        m = _PUNCT_RE.match(src, i)
        if m:
            append(("p", m.group(0), line))
            i = m.end()
            continue
        i += 1
    for entry in tpl_stack:
        toks[entry[0]] = ("tpl", "".join(entry[1]), entry[3])
    return toks, False


# =============================================================================== helpers

def _v(toks, i):
    return toks[i][1] if 0 <= i < len(toks) else None


def _is(toks, i, value, kind=None):
    if not (0 <= i < len(toks)):
        return False
    t = toks[i]
    return t[1] == value and (kind is None or t[0] == kind)


def _match_close(toks, i, end):
    """Index of the bracket closing toks[i] (any of ([{), or end-1 if unbalanced."""
    depth = 0
    for j in range(i, end):
        k, v, _ = toks[j]
        if k == "p":
            if v in ("(", "[", "{"):
                depth += 1
            elif v in (")", "]", "}"):
                depth -= 1
                if depth == 0:
                    return j
    return end - 1


def _join(tokens, limit=200):
    out = []
    for k, v, _ in tokens:
        if k == "str":
            out.append("'" + (v or "") + "'")
        elif k == "tpl":
            out.append("`" + (v or "") + "`")
        else:
            out.append(v)
    text = " ".join(out)
    text = re.sub(r"\s+([,):\]?.;])", r"\1", text)
    text = re.sub(r"([(\[.])\s+", r"\1", text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _split_top(tokens, sep=","):
    parts, cur, depth = [], [], 0
    for t in tokens:
        if t[0] == "p":
            if t[1] in ("(", "[", "{"):
                depth += 1
            elif t[1] in (")", "]", "}"):
                depth -= 1
            elif t[1] == sep and depth == 0:
                parts.append(cur)
                cur = []
                continue
            elif t[1] == "<":
                pass
        cur.append(t)
    if cur:
        parts.append(cur)
    return parts


def _params_info(tokens):
    parts = _split_top(tokens)
    required = 0
    names = []
    for p in parts:
        if not p:
            continue
        optional = any(t[0] == "p" and t[1] == "=" for t in p) or (p[0][1] == "...") or (
            len(p) > 1 and p[1][1] == "?")
        if not optional:
            required += 1
        first = next((t[1] for t in p if t[0] == "id" and t[1] not in ("public", "private", "protected", "readonly")), None)
        names.append(first or "?")
    return {"text": redact(_join(tokens))[0], "required": required, "count": len([p for p in parts if p]), "names": names}


def _string_value(tok):
    if tok is None:
        return None
    if tok[0] == "str":
        return tok[1]
    if tok[0] == "tpl" and tok[1] is not None and "{}" not in tok[1]:
        return tok[1]
    return None


def _url_from_token(tok):
    if tok is None or tok[0] not in ("str", "tpl") or tok[1] is None:
        return None
    text = tok[1]
    m = re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://[^/]*(/.*)?$", text)
    if m:
        text = m.group(1) or "/"
    while text.startswith("{}"):
        text = text[2:]
    if not text.startswith("/") or len(text) > 300 or " " in text:
        return None
    return text.split("?")[0].split("#")[0]


# =============================================================================== statements

def _block_kind(toks, i, end):
    j = i
    if _is(toks, j, "@", "p"):
        return True
    while j < end and toks[j][0] == "id" and toks[j][1] in _MODIFIERS:
        if toks[j][1] == "declare" and j + 1 < end and toks[j + 1][1] in ("function", "const", "let", "var"):
            return False
        j += 1
    if j < end and toks[j][0] == "id" and toks[j][1] in _BLOCK_KW:
        if toks[j][1] in ("module", "namespace") and j + 1 < end and toks[j + 1][1] in (".", "=", "("):
            return False
        return True
    return False


def split_statements(toks):
    stmts = []
    n = len(toks)
    i = 0
    while i < n:
        start = i
        block = _block_kind(toks, i, n)
        depth = 0
        seen_body = False
        j = i
        while j < n:
            k, v, ln = toks[j]
            if k == "p":
                if v in ("(", "[", "{"):
                    if v == "{" and depth == 0 and block:
                        seen_body = True
                    depth += 1
                elif v in (")", "]", "}"):
                    depth = max(0, depth - 1)
                    if depth == 0 and v == "}" and block and seen_body:
                        nxt = toks[j + 1] if j + 1 < n else None
                        if nxt and nxt[0] == "id" and nxt[1] in ("else", "catch", "finally"):
                            j += 1
                            continue
                        if nxt and nxt[1] == "while" and toks[start][1] == "do":
                            j += 1
                            continue
                        j += 1
                        break
                elif v == ";" and depth == 0:
                    j += 1
                    break
            if depth == 0 and j + 1 < n and toks[j + 1][2] > ln:
                nk, nv, _ = toks[j + 1]
                cont = (block and not seen_body) or (k == "p" and v in _CONT_PREV) or (k == "id" and v in _CONT_PREV_KW) \
                    or (nk == "p" and nv in _CONT_NEXT) or (nk == "id" and nv in _CONT_NEXT_KW) or nk == "tpl"
                if not cont:
                    j += 1
                    break
            j += 1
        if j <= start:
            j = start + 1
        stmts.append((start, j))
        i = j
    return stmts


# =============================================================================== extraction

class _Extractor:
    def __init__(self, rel, text, lang):
        self.rel = rel
        self.lines = text.split("\n")
        self.toks, truncated = tokenize(text)
        self.is_test = is_test_path(rel)
        self.facts = {
            "lang": lang, "adapter": ADAPTER_VERSION,
            "parse": {"ok": not truncated, "mode": "tokens", "error": "token budget exceeded" if truncated else None},
            "symbols": [], "imports": [], "exports": {}, "reexports": [], "scopes": {}, "env": [], "routes": [],
            "consumers": [], "sql": [], "config_refs": [], "dynamic": [], "tests": [], "module_lines": [],
            "mounts": [], "db_usage": [], "is_test": self.is_test, "cjs": False,
        }
        self.server_names = set()
        self.client_names = set(_CLIENT_NAMES)

    def scope(self, name):
        sc = self.facts["scopes"].get(name)
        if sc is None:
            sc = {"refs": {}, "attrs": {}, "calls": [], "bare": {}}
            self.facts["scopes"][name] = sc
        return sc

    def sym(self, name, kind, a, b, exported=False, extra=None):
        start = self.toks[a][2]
        end = self.toks[b - 1][2]
        body = "\n".join(ln.rstrip() for ln in self.lines[start - 1:end])
        s = {"name": name, "kind": kind, "start": start, "end": end, "parent": None, "exported": exported,
             "hash": sha256_text(body)[:16]}
        if extra:
            s.update(extra)
        self.facts["symbols"].append(s)
        return s

    # ------------------------------------------------------------------ references
    def collect(self, a, b, scope_names, skip=()):
        toks = self.toks
        targets = [self.scope(s) for s in scope_names]
        calls = set()
        refs, attrs, bare = {}, {}, {}
        j = a
        while j < b:
            k, v, ln = toks[j]
            if k == "id" and j not in skip:
                prev = toks[j - 1] if j > a else None
                if prev is not None and prev[0] == "p" and prev[1] in (".", "?."):
                    j += 1
                    continue
                nxt = toks[j + 1] if j + 1 < b else None
                if nxt is not None and nxt[1] == ":" and prev is not None and prev[1] in ("{", ",", "(") and prev[0] == "p":
                    j += 1
                    continue
                if v in _RESERVED and v not in ("require",):
                    j += 1
                    continue
                chain = [v]
                m = j + 1
                while m + 1 < b and toks[m][0] == "p" and toks[m][1] in (".", "?.") and toks[m + 1][0] == "id" and len(chain) < 5:
                    chain.append(toks[m + 1][1])
                    m += 2
                if v not in refs:
                    refs[v] = ln
                if len(chain) > 1:
                    key = ".".join(chain)
                    if key not in attrs:
                        attrs[key] = ln
                elif v not in bare:
                    bare[v] = ln
                if m < b and toks[m][1] == "(" and toks[m][0] == "p":
                    calls.add(".".join(chain))
                j = m
                continue
            j += 1
        for sc in targets:
            for name, ln in refs.items():
                sc["refs"].setdefault(name, ln)
            for name, ln in attrs.items():
                sc["attrs"].setdefault(name, ln)
            for name, ln in bare.items():
                sc["bare"].setdefault(name, ln)
            sc["calls"] = sorted(set(sc["calls"]) | calls)

    # ------------------------------------------------------------------ imports
    def parse_import(self, i, end, scope):
        toks = self.toks
        line = toks[i][2]
        j = i + 1
        type_only = False
        if _is(toks, j, "type", "id") and j + 1 < end and toks[j + 1][1] not in (",", "from", "="):
            type_only = True
            j += 1
        spec = _string_value(toks[j]) if j < end else None
        if spec is not None and toks[j][0] in ("str", "tpl"):
            self.add_import(spec, [], "side_effect", line, scope, type_only)
            return
        names = []
        if j < end and toks[j][0] == "id" and toks[j][1] not in ("{",):
            local = toks[j][1]
            if _is(toks, j + 1, "=", "p") and _is(toks, j + 2, "require", "id"):
                spec = _string_value(toks[j + 4]) if j + 4 < end else None
                if spec is not None:
                    self.add_import(spec, [["*", local]], "namespace", line, scope, type_only)
                return
            names.append(["default", local])
            j += 1
            if _is(toks, j, ",", "p"):
                j += 1
        if _is(toks, j, "*", "p") and _is(toks, j + 1, "as", "id") and j + 2 < end:
            names.append(["*", toks[j + 2][1]])
            j += 3
        elif _is(toks, j, "{", "p"):
            close = _match_close(toks, j, end)
            for part in _split_top(toks[j + 1:close]):
                part = [t for t in part if not (t[0] == "id" and t[1] == "type" and len(part) > 1 and part.index(t) == 0)]
                if not part:
                    continue
                imported = part[0][1]
                local = imported
                if len(part) >= 3 and part[1][1] == "as":
                    local = part[2][1]
                if imported and local:
                    names.append([imported, local])
            j = close + 1
        if _is(toks, j, "from", "id") and j + 1 < end:
            spec = _string_value(toks[j + 1])
            if spec is not None:
                kind = "namespace" if names and names[0][0] == "*" and len(names) == 1 else "named"
                self.add_import(spec, names, kind, line, scope, type_only)

    def add_import(self, spec, names, kind, line, scope, type_only=False, dynamic=False, extra=None):
        imp = {"spec": spec, "names": names, "kind": kind, "line": line, "scope": scope,
               "type_only": type_only, "dynamic": dynamic}
        if extra:
            imp.update(extra)
        self.facts["imports"].append(imp)

    def parse_export(self, i, end, stmt_start):
        toks = self.toks
        line = toks[i][2]
        j = i + 1
        type_only = False
        if _is(toks, j, "type", "id") and _is(toks, j + 1, "{", "p"):
            type_only = True
            j += 1
        if _is(toks, j, "*", "p"):
            alias = None
            k = j + 1
            if _is(toks, k, "as", "id"):
                alias = _v(toks, k + 1)
                k += 2
            if _is(toks, k, "from", "id"):
                spec = _string_value(toks[k + 1]) if k + 1 < end else None
                if spec is not None:
                    if alias:
                        self.facts["reexports"].append({"spec": spec, "names": [["*", alias]], "line": line, "star": False})
                        self.facts["exports"][alias] = {"reexport": spec, "name": "*"}
                        self.add_import(spec, [["*", alias]], "reexport", line, MODULE_SCOPE, type_only)
                    else:
                        self.facts["reexports"].append({"spec": spec, "names": [], "line": line, "star": True})
                        self.add_import(spec, [["*", "*"]], "reexport_star", line, MODULE_SCOPE, type_only)
            return
        if _is(toks, j, "{", "p"):
            close = _match_close(toks, j, end)
            pairs = []
            for part in _split_top(toks[j + 1:close]):
                part = [t for idx, t in enumerate(part) if not (idx == 0 and t[1] == "type" and len(part) > 1)]
                if not part:
                    continue
                local = part[0][1]
                exported = local
                if len(part) >= 3 and part[1][1] == "as":
                    exported = part[2][1]
                pairs.append([local, exported])
            k = close + 1
            if _is(toks, k, "from", "id") and k + 1 < end:
                spec = _string_value(toks[k + 1])
                if spec is not None:
                    self.facts["reexports"].append({"spec": spec, "names": pairs, "line": line, "star": False})
                    for local, exported in pairs:
                        self.facts["exports"][exported] = {"reexport": spec, "name": local}
                    self.add_import(spec, [[l, e] for l, e in pairs], "reexport", line, MODULE_SCOPE, type_only)
                return
            for local, exported in pairs:
                self.facts["exports"][exported] = {"local": local}
            self.collect(j, close + 1, [MODULE_SCOPE])
            return
        if _is(toks, j, "default", "id"):
            k = j + 1
            while k < end and toks[k][0] == "id" and toks[k][1] in ("async", "abstract"):
                k += 1
            if k < end and toks[k][1] in ("function", "class"):
                names = self.parse_declaration(k, end, stmt_start, exported=True, default=True)
                return names
            if k + 1 >= end or (k + 1 < end and toks[k + 1][1] == ";"):
                if k < end and toks[k][0] == "id":
                    self.facts["exports"]["default"] = {"local": toks[k][1]}
                    self.collect(k, end, [MODULE_SCOPE])
                    return
            self.sym("default", "value", stmt_start, end, exported=True)
            self.facts["exports"]["default"] = {"local": "default"}
            self.collect(k, end, ["default"])
            self.scan_special(k, end, "default")
            return
        if _is(toks, j, "=", "p"):
            self.facts["cjs"] = True
            k = j + 1
            if k < end and toks[k][0] == "id" and (k + 1 >= end or toks[k + 1][1] == ";"):
                self.facts["exports"]["default"] = {"local": toks[k][1]}
            else:
                self.sym("default", "value", stmt_start, end, exported=True)
                self.facts["exports"]["default"] = {"local": "default"}
            self.collect(k, end, [MODULE_SCOPE])
            return
        if _is(toks, j, "import", "id"):
            return
        return self.parse_declaration(j, end, stmt_start, exported=True)

    # ------------------------------------------------------------------ declarations
    def parse_declaration(self, j, end, stmt_start, exported=False, default=False):
        toks = self.toks
        while j < end and toks[j][0] == "id" and toks[j][1] in ("declare", "abstract", "async", "export", "default"):
            j += 1
        if j >= end:
            return None
        kw = toks[j][1]
        if kw == "function":
            k = j + 1
            if _is(toks, k, "*", "p"):
                k += 1
            name = toks[k][1] if k < end and toks[k][0] == "id" else None
            if name:
                k += 1
            if _is(toks, k, "<", "p"):
                depth = 0
                while k < end:
                    if toks[k][1] == "<":
                        depth += 1
                    elif toks[k][1] == ">":
                        depth -= 1
                        if depth == 0:
                            k += 1
                            break
                    k += 1
            params = None
            if _is(toks, k, "(", "p"):
                close = _match_close(toks, k, end)
                params = _params_info(toks[k + 1:close])
            sname = name or "default"
            self.sym(sname, "function", stmt_start, end, exported=exported or default, extra={"params": params})
            if exported:
                self.facts["exports"]["default" if default else sname] = {"local": sname}
            self.collect(stmt_start, end, [sname], skip={k - 1} if name else ())
            self.scan_special(stmt_start, end, sname)
            return [sname]
        if kw == "class":
            k = j + 1
            name = toks[k][1] if k < end and toks[k][0] == "id" and toks[k][1] not in ("extends", "implements") else None
            sname = name or "default"
            body = next((x for x in range(k, end) if toks[x][1] == "{" and toks[x][0] == "p"), None)
            methods = []
            prefix = None
            for d in range(stmt_start, j):
                if toks[d][1] == "Controller" and _is(toks, d - 1, "@", "p") and _is(toks, d + 1, "(", "p"):
                    prefix = _string_value(toks[d + 2]) if d + 2 < end else ""
            if body is not None:
                close = _match_close(toks, body, end)
                methods = self.class_members(body, close, sname, prefix)
            self.sym(sname, "class", stmt_start, end, exported=exported or default, extra={"methods": methods})
            if exported:
                self.facts["exports"]["default" if default else sname] = {"local": sname}
            self.collect(stmt_start, end, [sname], skip={k} if name else ())
            self.scan_special(stmt_start, end, sname)
            return [sname]
        if kw in ("interface", "enum") or (kw == "type" and j + 1 < end and toks[j + 1][0] == "id"):
            name = toks[j + 1][1] if j + 1 < end else None
            if not name:
                return None
            body = next((x for x in range(j, end) if toks[x][1] == "{" and toks[x][0] == "p"), None)
            fields = []
            if body is not None and (kw != "type" or toks[body - 1][1] == "="):
                fields = self.type_fields(body, _match_close(toks, body, end), enum=(kw == "enum"))
            kind = {"interface": "interface", "enum": "enum", "type": "type"}[kw]
            self.sym(name, kind, stmt_start, end, exported=exported, extra={"fields": fields})
            if exported:
                self.facts["exports"][name] = {"local": name, "type_only": kind in ("interface", "type")}
            self.collect(stmt_start, end, [name], skip={j + 1})
            return [name]
        if kw in ("namespace", "module") and j + 1 < end and toks[j + 1][0] in ("id", "str"):
            name = toks[j + 1][1]
            self.sym(name, "namespace", stmt_start, end, exported=exported)
            if exported:
                self.facts["exports"][name] = {"local": name}
            self.collect(stmt_start, end, [name], skip={j + 1})
            return [name]
        if kw in ("const", "let", "var", "using"):
            return self.variable_decl(j, end, stmt_start, exported)
        return None

    def variable_decl(self, j, end, stmt_start, exported):
        toks = self.toks
        declarators = _split_top(toks[j + 1:end] if not _is(toks, end - 1, ";", "p") else toks[j + 1:end - 1])
        names_all = []
        offset = j + 1
        name_idx = set()
        for decl in declarators:
            if not decl:
                offset += 1
                continue
            first = decl[0]
            names = []
            if first[0] == "id":
                names = [first[1]]
                name_idx.add(offset)
            elif first[1] in ("{", "["):
                close_rel = _match_close(decl, 0, len(decl))
                pattern = decl[1:close_rel]
                for part in _split_top(pattern):
                    ids = [t for t in part if t[0] == "id"]
                    if not ids:
                        continue
                    if len(part) >= 3 and part[1][1] == ":":
                        target = part[2][1] if part[2][0] == "id" else None
                        if target:
                            names.append(target)
                    else:
                        names.append(ids[0][1] if ids[0][1] != "..." else (ids[1][1] if len(ids) > 1 else None))
                names = [x for x in names if x]
            eq = next((idx for idx, t in enumerate(decl) if t[0] == "p" and t[1] == "="), None)
            extra = {}
            kind = "variable"
            if eq is not None:
                rhs = decl[eq + 1:]
                rk = 0
                if rhs and rhs[0][1] == "async":
                    rk = 1
                if len(rhs) > rk and rhs[rk][1] == "function":
                    p = next((x for x in range(rk, len(rhs)) if rhs[x][1] == "("), None)
                    if p is not None:
                        extra["params"] = _params_info(rhs[p + 1:_match_close(rhs, p, len(rhs))])
                    kind = "function"
                elif len(rhs) > rk and rhs[rk][1] == "(":
                    close = _match_close(rhs, rk, len(rhs))
                    nxt = rhs[close + 1][1] if close + 1 < len(rhs) else None
                    if nxt == "=>" or nxt == ":":
                        extra["params"] = _params_info(rhs[rk + 1:close])
                        kind = "function"
                elif len(rhs) > rk + 1 and rhs[rk][0] == "id" and rhs[rk + 1][1] == "=>":
                    extra["params"] = _params_info(rhs[rk:rk + 1])
                    kind = "function"
                elif len(rhs) > rk and rhs[rk][1] == "class":
                    kind = "class"
                rhs0 = rhs[0][1] if rhs else None
                if rhs0 and len(names) == 1:
                    base = rhs0
                    if rhs0 == "new" and len(rhs) > 1:
                        base = rhs[1][1]
                    if base in _SERVER_FACTORIES or (base == "express" and len(rhs) > 2 and rhs[2][1] == "Router"):
                        self.server_names.add(names[0])
                    if base == "axios" and len(rhs) > 2 and rhs[2][1] == "create":
                        self.client_names.add(names[0])
            for nm in names:
                self.sym(nm, kind, stmt_start, end, exported=exported, extra=dict(extra))
                if exported:
                    self.facts["exports"][nm] = {"local": nm}
            names_all.extend(names)
            offset += len(decl) + 1
        if names_all:
            self.collect(stmt_start, end, names_all, skip=name_idx)
            self.scan_special(stmt_start, end, names_all[0], decl_names=names_all)
        else:
            self.collect(stmt_start, end, [MODULE_SCOPE])
            self.scan_special(stmt_start, end, MODULE_SCOPE)
        return names_all

    def class_members(self, body, close, cls, prefix):
        toks = self.toks
        members = []
        k = body + 1
        pending_route = None
        while k < close:
            t = toks[k]
            if t[0] == "p" and t[1] in ("(", "[", "{"):
                k = _match_close(toks, k, close) + 1
                continue
            if t[1] == "@" and k + 1 < close:
                dec = toks[k + 1][1]
                if dec in _NEST_METHODS:
                    path = ""
                    if _is(toks, k + 2, "(", "p"):
                        path = _string_value(toks[k + 3]) if k + 3 < close else ""
                        path = path or ""
                    pending_route = (_NEST_METHODS[dec], path, toks[k][2])
                k += 2
                if _is(toks, k, "(", "p"):
                    k = _match_close(toks, k, close) + 1
                continue
            if t[0] == "id" and _is(toks, k + 1, "(", "p") and t[1] not in ("if", "for", "while", "switch", "catch", "function"):
                pclose = _match_close(toks, k + 1, close)
                members.append({"name": t[1], "params": _params_info(toks[k + 2:pclose])})
                if pending_route is not None:
                    full = "/" + "/".join(x.strip("/") for x in (prefix or "", pending_route[1]) if x and x.strip("/"))
                    self.facts["routes"].append({"methods": [pending_route[0]], "path": full, "handler": cls,
                                                 "framework": "nestjs", "line": pending_route[2], "scope": cls})
                    pending_route = None
                k = pclose + 1
                continue
            k += 1
        return members

    def type_fields(self, body, close, enum=False):
        toks = self.toks
        fields = []
        k = body + 1
        while k < close:
            t = toks[k]
            if t[0] == "p" and t[1] in ("(", "[", "{"):
                k = _match_close(toks, k, close) + 1
                continue
            if t[0] in ("id", "str") and (k == body + 1 or toks[k - 1][1] in (";", ",", "{", "readonly") or toks[k - 1][2] < t[2]):
                name = t[1]
                if name == "readonly" and k + 1 < close and toks[k + 1][0] == "id":
                    k += 1
                    continue
                optional = _is(toks, k + 1, "?", "p")
                colon = k + (2 if optional else 1)
                if enum and (_is(toks, k + 1, "=", "p") or _is(toks, k + 1, ",", "p") or k + 1 == close):
                    fields.append({"name": name, "optional": False, "type": None})
                elif _is(toks, colon, ":", "p"):
                    m = colon + 1
                    depth = 0
                    while m < close:
                        v = toks[m][1]
                        if toks[m][0] == "p" and v in ("(", "[", "{", "<"):
                            depth += 1
                        elif toks[m][0] == "p" and v in (")", "]", "}", ">"):
                            depth -= 1
                        elif depth <= 0 and v in (";", ","):
                            break
                        elif depth <= 0 and toks[m][2] > toks[m - 1][2] and toks[m - 1][1] not in ("|", "&", ":", "=>"):
                            break
                        m += 1
                    fields.append({"name": name, "optional": optional, "type": _join(toks[colon + 1:m], 80)})
                    k = m
                    continue
                elif _is(toks, k + 1, "(", "p"):
                    pclose = _match_close(toks, k + 1, close)
                    fields.append({"name": name, "optional": False, "type": "method(" + _join(toks[k + 2:pclose], 60) + ")"})
                    k = pclose + 1
                    continue
            k += 1
        return fields

    # ------------------------------------------------------------------ special patterns
    def scan_special(self, a, b, scope, decl_names=()):
        toks = self.toks
        facts = self.facts
        k = a
        while k < b:
            t = toks[k]
            v = t[1]
            if t[0] == "id":
                prev = toks[k - 1][1] if k > 0 else None
                after_dot = k > 0 and toks[k - 1][0] == "p" and prev in (".", "?.")
                if v == "require" and not after_dot and _is(toks, k + 1, "(", "p"):
                    self._require(k, b, scope, decl_names)
                elif v == "import" and _is(toks, k + 1, "(", "p"):
                    self._dynamic_import(k, b, scope, decl_names)
                elif v in ("jest", "vi") and _is(toks, k + 1, ".", "p") and _v(toks, k + 2) in (
                        "mock", "doMock", "unmock", "requireActual", "importActual", "requireMock", "importMock") \
                        and _is(toks, k + 3, "(", "p"):
                    spec = _string_value(toks[k + 4]) if k + 4 < b else None
                    if spec:
                        self.add_import(spec, [], "mock", t[2], scope, extra={"mock": True})
                elif v == "process" and not after_dot and _is(toks, k + 1, ".", "p") and _v(toks, k + 2) == "env":
                    self._env(k + 3, b, scope, t[2], decl_names)
                elif v == "import" and _is(toks, k + 1, ".", "p") and _v(toks, k + 2) == "meta" and _v(toks, k + 4) == "env":
                    self._env(k + 5, b, scope, t[2], decl_names)
                elif v == "fetch" and not after_dot and _is(toks, k + 1, "(", "p") and k + 2 < b:
                    path = _url_from_token(toks[k + 2])
                    if path:
                        close = _match_close(toks, k + 1, b)
                        method = "GET"
                        for m in range(k + 3, close):
                            if toks[m][1] == "method" and _is(toks, m + 1, ":", "p") and m + 2 < close:
                                mv = _string_value(toks[m + 2])
                                if mv:
                                    method = mv.upper()
                        facts["consumers"].append({"method": method, "path": path, "line": t[2], "scope": scope,
                                                   "via": "fetch"})
                elif not after_dot and _is(toks, k + 1, ".", "p") and k + 3 < b and toks[k + 2][0] == "id" \
                        and _is(toks, k + 3, "(", "p"):
                    self._member_call(k, b, scope)
                elif self.is_test and not after_dot and v in ("test", "it", "describe") and _is(toks, k + 1, "(", "p"):
                    name = _string_value(toks[k + 2]) if k + 2 < b else None
                    if name is None and k + 2 < b and toks[k + 2][0] == "tpl":
                        name = toks[k + 2][1]
                    if name is not None and v != "describe":
                        facts["tests"].append({"name": name[:120], "id": self.rel + "::" + name[:120], "line": t[2],
                                               "end": toks[_match_close(toks, k + 1, b)][2], "scope": scope})
                elif v == "prisma" or (v.endswith("prisma") and not after_dot):
                    if _is(toks, k + 1, ".", "p") and _is(toks, k + 3, ".", "p") and _v(toks, k + 4) in _PRISMA_OPS:
                        model = _v(toks, k + 2)
                        if model and not model.startswith("$"):
                            facts["db_usage"].append({"model": model, "op": _v(toks, k + 4), "line": t[2], "scope": scope})
                elif not after_dot and _CONFIG_BASE.search(v) and _is(toks, k + 1, ".", "p") and k + 2 < b:
                    chain = []
                    m = k + 1
                    while m + 1 < b and toks[m][1] == "." and toks[m + 1][0] == "id" and len(chain) < 6:
                        chain.append(toks[m + 1][1])
                        m += 2
                    if chain and chain[0] in ("get", "has") and _is(toks, m, "(", "p") and m + 1 < b:
                        key = _string_value(toks[m + 1])
                        if key:
                            facts["config_refs"].append({"key": key, "line": t[2], "scope": scope})
                    elif len(chain) >= 2 and chain[-1] not in ("get", "has", "set"):
                        facts["config_refs"].append({"key": ".".join(chain), "line": t[2], "scope": scope})
            elif t[0] in ("str", "tpl") and t[1] and len(t[1]) > 6:
                for table, op in sql_tables(t[1]):
                    facts["sql"].append({"table": table, "op": op, "line": t[2], "scope": scope})
            k += 1

    def _binding_before(self, k):
        """Inspect tokens before a require()/import() call for `const X =` or `const {a} =` patterns."""
        toks = self.toks
        m = k - 1
        if m >= 0 and toks[m][1] == "await":
            m -= 1
        if m < 0 or toks[m][1] != "=":
            return None
        m -= 1
        if m >= 0 and toks[m][0] == "id":
            return ("ns", toks[m][1])
        if m >= 0 and toks[m][1] == "}":
            depth = 0
            n = m
            while n >= 0:
                if toks[n][1] == "}":
                    depth += 1
                elif toks[n][1] == "{":
                    depth -= 1
                    if depth == 0:
                        break
                n -= 1
            pairs = []
            for part in _split_top(toks[n + 1:m]):
                ids = [t[1] for t in part if t[0] == "id"]
                if not ids:
                    continue
                if len(part) >= 3 and part[1][1] == ":":
                    pairs.append([ids[0], ids[-1]])
                else:
                    pairs.append([ids[0], ids[0]])
            return ("named", pairs)
        return None

    @staticmethod
    def _binding_scope(binding, scope, decl_names):
        if not binding or not decl_names:
            return scope
        locals_ = [binding[1]] if binding[0] == "ns" else [p[1] for p in binding[1]]
        return MODULE_SCOPE if locals_ and all(x in decl_names for x in locals_) else scope

    def _require(self, k, b, scope, decl_names=()):
        toks = self.toks
        spec = _string_value(toks[k + 2]) if k + 2 < b else None
        close = _match_close(toks, k + 1, b)
        if spec is None:
            self.facts["dynamic"].append({"kind": "dynamic_import", "line": toks[k][2], "scope": scope,
                                          "detail": "require() with a non-literal argument"})
            return
        binding = self._binding_before(k)
        scope = self._binding_scope(binding, scope, decl_names)
        member = _v(toks, close + 2) if _is(toks, close + 1, ".", "p") else None
        if binding and binding[0] == "ns":
            names = [[member, binding[1]]] if member else [["*", binding[1]]]
            self.add_import(spec, names, "require", toks[k][2], scope)
        elif binding and binding[0] == "named":
            self.add_import(spec, binding[1], "require", toks[k][2], scope)
        else:
            self.add_import(spec, [["*", "*"]] if member is None else [[member, member]], "require_side_effect",
                            toks[k][2], scope)

    def _dynamic_import(self, k, b, scope, decl_names=()):
        toks = self.toks
        spec = _string_value(toks[k + 2]) if k + 2 < b else None
        if spec is None:
            self.facts["dynamic"].append({"kind": "dynamic_import", "line": toks[k][2], "scope": scope,
                                          "detail": "import() with a non-literal specifier"})
            return
        binding = self._binding_before(k)
        scope = self._binding_scope(binding, scope, decl_names)
        names = [["*", "*"]]
        if binding and binding[0] == "ns":
            names = [["*", binding[1]]]
        elif binding and binding[0] == "named":
            names = binding[1]
        self.add_import(spec, names, "dynamic", toks[k][2], scope, dynamic=True)

    def _env(self, k, b, scope, line, decl_names):
        toks = self.toks
        if _is(toks, k, ".", "p") and k + 1 < b and toks[k + 1][0] == "id":
            self.facts["env"].append({"name": toks[k + 1][1], "line": line, "scope": scope, "required": False,
                                      "default": _v(toks, k + 2) in ("||", "??")})
        elif _is(toks, k, "[", "p") and k + 1 < b:
            name = _string_value(toks[k + 1])
            if name:
                self.facts["env"].append({"name": name, "line": line, "scope": scope, "required": False, "default": False})
        elif decl_names and _v(toks, k - 4) == "=":
            for nm in decl_names:
                if re.fullmatch(r"[A-Z][A-Z0-9_]*", nm):
                    self.facts["env"].append({"name": nm, "line": line, "scope": scope, "required": False, "default": False})

    def _member_call(self, k, b, scope):
        toks = self.toks
        recv = toks[k][1]
        meth = toks[k + 2][1]
        line = toks[k][2]
        arg = toks[k + 4] if k + 4 < b else None
        close = _match_close(toks, k + 3, b)
        if meth == "use" and arg is not None and arg[0] in ("str", "tpl"):
            prefix = _string_value(arg)
            args = _split_top(toks[k + 4:close])
            if prefix and len(args) >= 2 and args[-1] and args[-1][0][0] == "id":
                ref = ".".join(t[1] for t in args[-1] if t[0] == "id")
                self.facts["mounts"].append({"prefix": prefix, "ref": ref, "line": line, "receiver": recv})
            return
        if meth == "route" and arg is not None:
            path = _string_value(arg)
            m = close + 1
            while path and _is(toks, m, ".", "p") and _v(toks, m + 1) in HTTP_METHODS | {"all"} and _is(toks, m + 2, "(", "p"):
                c2 = _match_close(toks, m + 2, b)
                args = _split_top(toks[m + 3:c2])
                handler = ".".join(t[1] for t in args[-1] if t[0] == "id") if args and args[-1] and args[-1][0][0] == "id" and len(args[-1]) <= 5 else None
                self.facts["routes"].append({"methods": [toks[m + 1][1].upper().replace("ALL", "ANY")], "path": path,
                                             "handler": None, "handler_ref": handler, "framework": "express",
                                             "line": line, "scope": scope, "receiver": recv})
                m = c2 + 1
            return
        if meth not in HTTP_METHODS and meth != "all":
            return
        path_tok = arg
        path = _url_from_token(path_tok) if path_tok is not None else None
        literal = _string_value(path_tok) if path_tok is not None else None
        if path is None and literal is None:
            return
        args = _split_top(toks[k + 4:close])
        is_server = recv in self.server_names
        is_client = recv in self.client_names
        if not is_server and not is_client:
            is_server = len(args) >= 2 and literal is not None and literal.startswith("/") and recv not in ("cy", "page", "request")
        if is_server and literal is not None and (literal.startswith("/") or literal == "*"):
            handler = None
            last = args[-1] if args else None
            if last and last[0][0] == "id" and len(last) <= 5 and all(t[0] == "id" or t[1] == "." for t in last):
                handler = ".".join(t[1] for t in last if t[0] == "id")
            self.facts["routes"].append({"methods": ["ANY" if meth == "all" else meth.upper()], "path": literal,
                                         "handler": None, "handler_ref": handler, "framework": "express",
                                         "line": line, "scope": scope, "receiver": recv})
        elif path:
            self.facts["consumers"].append({"method": "ANY" if meth == "all" else meth.upper(), "path": path,
                                            "line": line, "scope": scope, "via": recv + "." + meth})

    # ------------------------------------------------------------------ driver
    def run(self):
        toks = self.toks
        for a, b in split_statements(toks):
            k = a
            while k < b and toks[k][1] == "@" and toks[k][0] == "p":
                k += 2
                while k < b and toks[k][1] == "." and toks[k][0] == "p":
                    k += 2
                if _is(toks, k, "(", "p"):
                    k = _match_close(toks, k, b) + 1
            if k >= b:
                continue
            t = toks[k]
            first_line = toks[a][2]
            last_line = toks[b - 1][2]
            if t[0] == "id" and t[1] == "import" and not (_is(toks, k + 1, "(", "p") or _is(toks, k + 1, ".", "p")):
                self.parse_import(k, b, MODULE_SCOPE)
                self.facts["module_lines"].append({"kind": "import", "start": first_line, "end": last_line})
                continue
            if t[0] == "id" and t[1] == "export":
                before = len(self.facts["symbols"])
                self.parse_export(k, b, a)
                kind = "export" if len(self.facts["symbols"]) == before else "decl"
                if kind == "export":
                    self.facts["module_lines"].append({"kind": "export", "start": first_line, "end": last_line})
                continue
            if t[0] == "id" and t[1] in ("function", "class", "const", "let", "var", "interface", "enum", "abstract",
                                          "declare", "namespace", "async", "using") \
                    or (t[0] == "id" and t[1] == "type" and k + 2 < b and toks[k + 1][0] == "id"
                        and toks[k + 2][1] in ("=", "<")) \
                    or (t[0] == "id" and t[1] == "module" and k + 1 < b and toks[k + 1][0] in ("id", "str")):
                if t[1] == "async" and not _is(toks, k + 1, "function", "id"):
                    pass
                else:
                    names = self.parse_declaration(k, b, a)
                    if names:
                        continue
            if t[0] == "id" and t[1] in ("module", "exports") and _is(toks, k + 1, ".", "p"):
                if self._cjs_export(k, b, a):
                    continue
            if t[0] == "str" and t[1] in ("use strict", "use client", "use server"):
                self.facts["module_lines"].append({"kind": "directive", "start": first_line, "end": last_line})
                continue
            scope = MODULE_SCOPE
            if self.is_test and any(tt[0] == "id" and tt[1] in ("test", "it", "describe") for tt in toks[k:min(b, k + 3)]):
                scope = "test@L%d" % first_line
                self.sym(scope, "test_block", a, b)
            self.collect(k, b, [scope])
            self.scan_special(k, b, scope)
            self.facts["module_lines"].append({"kind": "other", "start": first_line, "end": last_line})
        if self.facts["cjs"] and "default" not in self.facts["exports"]:
            pass

    def _cjs_export(self, k, b, a):
        toks = self.toks
        if toks[k][1] == "module" and _v(toks, k + 2) == "exports":
            m = k + 3
        elif toks[k][1] == "exports":
            m = k + 1
        else:
            return False
        self.facts["cjs"] = True
        if _is(toks, m, "=", "p"):
            rhs = m + 1
            if rhs < b and toks[rhs][1] == "{":
                close = _match_close(toks, rhs, b)
                self.sym("module.exports", "value", a, b, exported=True)
                self.facts["exports"]["default"] = {"local": "module.exports"}
                for part in _split_top(toks[rhs + 1:close]):
                    ids = [t for t in part if t[0] == "id"]
                    if not ids:
                        continue
                    key = ids[0][1]
                    if len(part) >= 3 and part[1][1] == ":" and part[2][0] == "id" and len(part) == 3:
                        self.facts["exports"][key] = {"local": part[2][1]}
                    elif len(part) == 1:
                        self.facts["exports"][key] = {"local": key}
                    else:
                        self.facts["exports"][key] = {"local": "module.exports"}
                self.collect(rhs, b, ["module.exports"])
                self.scan_special(rhs, b, "module.exports")
                return True
            if rhs < b and toks[rhs][0] == "id" and (rhs + 1 >= b or toks[rhs + 1][1] == ";"):
                self.facts["exports"]["default"] = {"local": toks[rhs][1]}
                self.collect(rhs, b, [MODULE_SCOPE])
                return True
            self.sym("module.exports", "value", a, b, exported=True)
            self.facts["exports"]["default"] = {"local": "module.exports"}
            self.collect(rhs, b, ["module.exports"])
            self.scan_special(rhs, b, "module.exports")
            return True
        if _is(toks, m, ".", "p") and m + 2 < b and toks[m + 1][0] == "id" and _is(toks, m + 2, "=", "p"):
            name = toks[m + 1][1]
            rhs = m + 3
            if rhs < b and toks[rhs][0] == "id" and (rhs + 1 >= b or toks[rhs + 1][1] == ";") and toks[rhs][1] != "function":
                self.facts["exports"][name] = {"local": toks[rhs][1]}
                self.collect(rhs, b, [MODULE_SCOPE])
                return True
            kind = "function" if rhs < b and toks[rhs][1] in ("function", "async", "(") else "value"
            self.sym(name, kind, a, b, exported=True)
            self.facts["exports"][name] = {"local": name}
            self.collect(rhs, b, [name])
            self.scan_special(rhs, b, name)
            return True
        return False


def is_test_path(rel: str) -> bool:
    name = rel.split("/")[-1]
    if re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", name):
        return True
    parts = rel.split("/")[:-1]
    return "__tests__" in parts or (any(p in ("test", "tests", "e2e", "cypress") for p in parts))


def extract(rel: str, text: str, lang: str = "js") -> dict:
    ex = _Extractor(rel, text, lang)
    try:
        ex.run()
    except (RecursionError, MemoryError, IndexError) as exc:
        ex.facts["parse"] = {"ok": False, "mode": "partial", "error": type(exc).__name__ + ": " + str(exc)[:120]}
    return ex.facts
