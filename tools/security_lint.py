"""AST security lint for the shipped skill code.

Fails on: eval/exec/compile builtins, shell=True, os.system/os.popen, subprocess calls whose
command is not a list, pickle/marshal/shelve, non-literal __import__/import_module, network
modules, and filesystem writes outside the modules allowed to write.

Usage: python tools/security_lint.py
"""

import ast
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(REPO, "skills", "blast-radius", "scripts")
NETWORK = {"socket", "ssl", "http", "urllib", "ftplib", "smtplib", "poplib", "imaplib", "telnetlib", "xmlrpc",
           "requests", "httpx", "aiohttp", "asyncio"}
BANNED_MODULES = {"pickle", "marshal", "shelve", "dill", "ctypes"}
WRITE_ALLOWED = {"util.py", "cache.py"}
TEMPDIR_ALLOWED = {"gitio.py"}
SUBPROCESS_ALLOWED = {"subproc.py"}


def lint_file(path):
    problems = []
    name = os.path.basename(path)
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=path)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for m in mods:
                top = m.split(".")[0]
                if top in NETWORK:
                    problems.append("%s:%d network module %s" % (name, node.lineno, m))
                if top in BANNED_MODULES:
                    problems.append("%s:%d banned module %s" % (name, node.lineno, m))
                if top == "subprocess" and name not in SUBPROCESS_ALLOWED:
                    problems.append("%s:%d subprocess outside subproc.py" % (name, node.lineno))
        if isinstance(node, ast.Call):
            func = node.func
            fname = func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) else None)
            base = func.value.id if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) else None
            if isinstance(func, ast.Name) and fname in ("eval", "exec", "compile"):
                problems.append("%s:%d builtin %s()" % (name, node.lineno, fname))
            if base == "os" and fname in ("system", "popen", "execv", "execve", "spawnv", "startfile"):
                problems.append("%s:%d os.%s()" % (name, node.lineno, fname))
            for kw in node.keywords:
                if kw.arg == "shell" and not (isinstance(kw.value, ast.Constant) and kw.value.value is False):
                    problems.append("%s:%d shell= not False" % (name, node.lineno))
            if base == "subprocess" and fname in ("run", "Popen", "call", "check_call", "check_output") and node.args:
                if isinstance(node.args[0], (ast.Constant, ast.JoinedStr, ast.BinOp)):
                    problems.append("%s:%d subprocess with a string command" % (name, node.lineno))
            if (isinstance(func, ast.Name) and fname == "__import__") or fname == "import_module":
                if not (node.args and isinstance(node.args[0], ast.Constant)):
                    problems.append("%s:%d dynamic import with a non-literal name" % (name, node.lineno))
            if isinstance(func, ast.Name) and fname == "open" and name not in WRITE_ALLOWED:
                mode = None
                if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                    mode = node.args[1].value
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                        mode = kw.value.value
                if mode and any(c in str(mode) for c in "wax+"):
                    problems.append("%s:%d open() for writing outside the output modules" % (name, node.lineno))
            if base in ("os", "shutil") and fname in ("makedirs", "mkdir", "remove", "unlink", "rmtree", "rename",
                                                      "replace", "copy", "copyfile", "copytree", "move") \
                    and name not in WRITE_ALLOWED | TEMPDIR_ALLOWED:
                problems.append("%s:%d filesystem mutation %s.%s()" % (name, node.lineno, base, fname))
            if base == "os" and fname == "fdopen" and name not in WRITE_ALLOWED:
                problems.append("%s:%d os.fdopen outside the output modules" % (name, node.lineno))
    return problems


def main():
    problems = []
    count = 0
    for base, _dirs, files in os.walk(SCRIPTS):
        for f in sorted(files):
            if f.endswith(".py"):
                count += 1
                problems.extend(lint_file(os.path.join(base, f)))
    for p in problems:
        print("FAIL " + p)
    print("security_lint: %d files, %d problem(s)" % (count, len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
