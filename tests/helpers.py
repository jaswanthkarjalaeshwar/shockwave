"""Shared test helpers: CLI runners, synthetic repositories, deterministic git, schema checks."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_DIR = os.path.join(REPO_ROOT, "skills", "shockwave")
SCRIPT = os.path.join(SKILL_DIR, "scripts", "shockwave.py")
FIXTURES = os.path.join(REPO_ROOT, "fixtures")
SCHEMA = os.path.join(SKILL_DIR, "assets", "schemas", "report.schema.json")

sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))

from shockwave_lib import cli  # noqa: E402
from shockwave_lib.schema_validate import validate  # noqa: E402

with open(SCHEMA, "r", encoding="utf-8") as _fh:
    REPORT_SCHEMA = json.load(_fh)

_TMP_ROOT = None


def tmp_root():
    global _TMP_ROOT
    if _TMP_ROOT is None:
        _TMP_ROOT = tempfile.mkdtemp(prefix="br-tests-")
    return _TMP_ROOT


def new_dir(name="repo"):
    return tempfile.mkdtemp(prefix=name + "-", dir=tmp_root())


def write_files(root, files):
    for rel, content in files.items():
        path = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = content.encode("utf-8") if isinstance(content, str) else content
        with open(path, "wb") as fh:
            fh.write(data)
    return root


def make_repo(files, name="repo"):
    return write_files(new_dir(name), files)


def copy_fixture(name):
    dst = os.path.join(new_dir(name), name)
    shutil.copytree(os.path.join(FIXTURES, name), dst)
    return dst


_GIT_ENV = None


def git_env():
    global _GIT_ENV
    if _GIT_ENV is None:
        cfg = os.path.join(tmp_root(), "empty-gitconfig")
        open(cfg, "w").close()
        env = dict(os.environ)
        for k in list(env):
            if k.startswith("GIT_"):
                del env[k]
        env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": cfg, "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
                    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z", "GIT_TERMINAL_PROMPT": "0"})
        _GIT_ENV = env
    return _GIT_ENV


def git(repo, *args, check=True):
    cmd = ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "core.autocrlf=false",
           "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=" + os.devnull] + list(args)
    res = subprocess.run(cmd, cwd=repo, env=git_env(), capture_output=True, timeout=120)
    if check and res.returncode != 0:
        raise AssertionError("git %s failed: %s" % (" ".join(args), res.stderr.decode("utf-8", "replace")))
    return res.stdout.decode("utf-8", "replace")


def git_init(repo, message="initial"):
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


def commit_all(repo, message):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


def run_cli(args, timeout=300, cwd=None, script=SCRIPT, python=None):
    cmd = [python or sys.executable, "-I", script] + list(args)
    res = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=cwd)
    return res.returncode, res.stdout.decode("utf-8", "replace"), res.stderr.decode("utf-8", "replace")


def run_inproc(args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(args))
    return code, out.getvalue(), err.getvalue()


def analyze(args, inproc=True):
    """Run a command with --format json and return (exit_code, report_dict)."""
    argv = list(args) + ["--format", "json", "--deterministic"]
    code, out, err = run_inproc(argv) if inproc else run_cli(argv)
    try:
        report = json.loads(out) if out.strip() else None
    except ValueError:
        raise AssertionError("non-JSON output (exit %s): %s\nstderr: %s" % (code, out[:500], err[:500]))
    return code, report


def schema_errors(report):
    return validate(report, REPORT_SCHEMA)


def readme_example():
    """The first code block under "Example" in the README, line by line."""
    with open(os.path.join(REPO_ROOT, "README.md"), encoding="utf-8") as fh:
        block = fh.read().partition("\n## Example\n")[2].split("```")[1]
    return [line for line in block.splitlines()[1:] if line]


def not_printed(example, output):
    """The lines of an example that a report does not show. A line that ends in three dots was cut there."""
    shown = output.splitlines()
    return [line for line in example if not any(s.startswith(line[:-4]) if line.endswith(" ...") else s == line for s in shown)]


def impacted(report, cls=None):
    files = report["impact"]["files"]
    return {f["path"] for f in files if cls is None or f["class"] == cls}


def changed_symbols(report):
    return {(s["path"], s["name"]): s["change"] for s in report["changes"]["symbols"]}


def evidence_ids(report):
    return {e["id"] for e in report["evidence"]}


def all_evidence_refs(report):
    refs = set()
    for f in report["findings"]:
        refs.update(f["evidence"])
    for f in report.get("impact", {}).get("files", []):
        refs.update(f["evidence"])
    for f in report.get("risk", {}).get("factors", []):
        refs.update(f["evidence"])
    return refs


def build_graph(files):
    """Index and link a synthetic tree in-process (no git). Returns (graph, linker, index, root_dir)."""
    from shockwave_lib.fsguard import RepoRoot
    from shockwave_lib.indexer import Budgets, build_index
    from shockwave_lib.linker import Linker
    from shockwave_lib.snapshot import FsSnapshot
    root_dir = make_repo(files)
    index = build_index(FsSnapshot(RepoRoot(root_dir)), Budgets())
    linker = Linker(index)
    graph = linker.build()
    return graph, linker, index, root_dir


def edges_between(graph, src, dst, kind=None):
    return [e for e in graph.edges if e["src"] == src and e["dst"] == dst and (kind is None or e["kind"] == kind)]
