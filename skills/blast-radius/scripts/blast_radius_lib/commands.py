"""Command implementations: capabilities, analyze, dependents, symbols, graph."""

from __future__ import annotations

import os
import platform
import re
import sys
import tempfile

from . import __version__, changes as chg
from .diffparse import ApplyError, FileDiff, apply_hunks, parse_unified_diff
from .fsguard import RepoRoot
from .gitio import Git, GitError, git_available
from .graph import file_id
from .impact import Traversal, aggregate_files, classify, external_consumers, merge_ghosts
from .indexer import Budgets, build_index, index_single
from .linker import Linker
from .report import Report
from .risk import assess
from .sanitize import clean_label
from .snapshot import EmptySnapshot, FsSnapshot, GitSnapshot, OverlaySnapshot
from .testintel import analyze_tests
from .util import BoundaryError, UsageError, decode_text, sha256_bytes, stable_id

GIT_SELECTORS = ("staged", "unstaged", "worktree", "revs")
MAX_DIFF_BYTES = 64 << 20


class Result:
    def __init__(self, report, exit_code):
        self.report = report
        self.exit_code = exit_code


class IndexView:
    def __init__(self, records, facts, texts, label):
        self.records = records
        self.facts = facts
        self.texts = texts
        self.label = label


# =============================================================================== capabilities

def _git_version():
    if not git_available():
        return None
    from . import subproc
    import shutil
    try:
        res = subproc.run([shutil.which("git"), "--version"], cwd=tempfile.gettempdir(), env={"PATH": os.environ.get("PATH", ""),
                          "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}, timeout=15, max_stdout=4096)
        return res.stdout.decode("ascii", "replace").strip().replace("git version ", "") or None
    except (OSError, ValueError):
        return None


def capabilities_dict(root=None):
    git_ver = _git_version()
    available = ["python", "filesystem_read"]
    unavailable = []
    if git_ver:
        available.append("git")
    else:
        unavailable.append({"capability": "git", "effect": "--staged/--unstaged/--worktree/--base selectors are blocked; "
                                                           "use --files, --symbol, --diff-file or --proposal-file"})
    unavailable.append({"capability": "network", "effect": "not used by design; all analysis is local"})
    unavailable.append({"capability": "code_execution", "effect": "repository code, tests and hooks are never run; "
                                                                  "test commands are advisory strings"})
    mode = "restricted"
    repo_info = None
    if root is not None:
        is_git = git_ver is not None and os.path.exists(os.path.join(root.real, ".git"))
        mode = "full" if is_git else "standard"
        repo_info = {"name": root.name, "git_work_tree_detected": is_git}
    try:
        import tomllib  # noqa: F401
        toml = True
    except ImportError:
        toml = False
    return {
        "tool": {"name": "blast-radius", "version": __version__},
        "python": {"version": platform.python_version(), "implementation": platform.python_implementation(),
                   "supported": sys.version_info >= (3, 10), "tomllib": toml},
        "git": {"available": git_ver is not None, "version": git_ver},
        "network": {"permitted": False, "reason": "BlastRadius performs no network access"},
        "filesystem": {"read": "explicit --repo root only, no symlink following", "write": "only --json-out, --md-out and --cache-dir"},
        "execution_mode": mode,
        "repository": repo_info,
        "capabilities": {"available": available, "unavailable": unavailable},
        "selectors": {
            "full": ["--staged", "--unstaged", "--worktree", "--base/--head", "--diff-file", "--files", "--symbol", "--proposal-file"],
            "standard": ["--diff-file", "--files", "--symbol", "--proposal-file"],
            "restricted": ["--diff-file (no --repo: changed files and hunks only, no impact)"],
        }[mode],
        "languages": {"python": "ast (supported)", "javascript_typescript": "tokenizer (heuristic)",
                      "config": "JSON, TOML (Python 3.11+), INI, .env templates", "sql": "DDL statements (regex)",
                      "other": "Prisma schema, Dockerfile, GitHub workflows, package manifests"},
    }


# =============================================================================== helpers

def _selector(args):
    picks = []
    if getattr(args, "staged", False):
        picks.append("staged")
    if getattr(args, "unstaged", False):
        picks.append("unstaged")
    if getattr(args, "worktree", False):
        picks.append("worktree")
    if getattr(args, "base", None):
        picks.append("revs")
    if getattr(args, "diff_file", None):
        picks.append("diff_file")
    if getattr(args, "files", None):
        picks.append("files")
    if getattr(args, "symbol", None):
        picks.append("symbols")
    if getattr(args, "proposal_file", None):
        picks.append("proposal")
    if getattr(args, "head", None) and "revs" not in picks:
        raise UsageError("--head requires --base")
    if len(picks) != 1:
        raise UsageError("choose exactly one change selector: --staged, --unstaged, --worktree, --base, --diff-file, "
                         "--files, --symbol or --proposal-file")
    return picks[0]


def _read_user_file(path, limit=MAX_DIFF_BYTES):
    real = os.path.realpath(path)
    if not os.path.isfile(real):
        raise UsageError("file not found: %s" % path)
    if os.path.getsize(real) > limit:
        raise BoundaryError("input file exceeds %d bytes: %s" % (limit, os.path.basename(path)))
    with open(real, "rb") as fh:
        return fh.read(limit + 1)


def _symbol_arg(root, raw):
    if "::" not in raw:
        raise UsageError("--symbol expects PATH::NAME, got %r" % raw)
    path, name = raw.rsplit("::", 1)
    rel = root.user_path(path)
    if not re.fullmatch(r"[A-Za-z_$][\w$.]*|test@L\d+", name):
        raise UsageError("invalid symbol name: %r" % name)
    return rel, name


def _untracked_diffs(rels):
    out = []
    for rel in rels:
        fd = FileDiff()
        fd.status = "added"
        fd.new_path = rel
        fd.old_path = None
        out.append(fd)
    return out


def _detect_and_overlay(filediffs, current, root, forced):
    """For diff-file mode: decide whether the diff is applied and build old/new snapshots in memory."""
    votes = {"implemented": 0, "proposed": 0}
    mismatched = []
    old_over, new_over = {}, {}
    cache = {}

    def content(rel):
        if rel not in cache:
            data, _ = root.safe_read(rel, 8 << 20)
            cache[rel] = data
        return cache[rel]

    for fd in filediffs:
        if fd.binary:
            continue
        if fd.status == "added":
            exists = content(fd.new_path) is not None
            votes["implemented" if exists else "proposed"] += 1
            body = "\n".join(s for h in fd.hunks for t, s in h.lines if t == "+") + "\n"
            new_over[fd.new_path] = body.encode("utf-8")
            old_over[fd.new_path] = None
            continue
        if fd.status == "deleted":
            exists = content(fd.old_path) is not None
            votes["proposed" if exists else "implemented"] += 1
            body = "\n".join(s for h in fd.hunks for t, s in h.lines if t == "-") + "\n"
            old_over[fd.old_path] = body.encode("utf-8")
            new_over[fd.old_path] = None
            continue
        cur_new = content(fd.new_path) if fd.new_path else None
        cur_old = content(fd.old_path) if fd.old_path else None
        done = False
        if forced in (None, "implemented") and cur_new is not None:
            try:
                old_text = apply_hunks(decode_text(cur_new), fd, reverse=True)
                votes["implemented"] += 1
                old_over[fd.old_path] = old_text.encode("utf-8")
                if fd.old_path != fd.new_path:
                    old_over[fd.new_path] = None
                done = True
            except ApplyError:
                pass
        if not done and forced in (None, "proposed") and cur_old is not None:
            try:
                new_text = apply_hunks(decode_text(cur_old), fd, reverse=False)
                votes["proposed"] += 1
                new_over[fd.new_path] = new_text.encode("utf-8")
                if fd.old_path != fd.new_path:
                    new_over[fd.old_path] = None
                done = True
            except ApplyError:
                pass
        if not done:
            mismatched.append(fd.new_path or fd.old_path)
    if forced:
        status = forced
        basis = "set by --change-status"
    elif votes["implemented"] and not votes["proposed"]:
        status, basis = "implemented", "the diff reverse-applies to the working tree (already applied)"
    elif votes["proposed"] and not votes["implemented"]:
        status, basis = "proposed", "the diff applies forward to the working tree (not yet applied)"
    else:
        status = "unknown"
        basis = "the diff matches the working tree in neither or both directions (%d applied, %d not applied)" % (
            votes["implemented"], votes["proposed"])
    if status == "implemented":
        new_snap = current
        old_snap = OverlaySnapshot(current, {k: v for k, v in old_over.items()}, "before (reconstructed from diff)")
    elif status == "proposed":
        old_snap = current
        new_snap = OverlaySnapshot(current, {k: v for k, v in new_over.items()}, "after (diff applied in memory)")
    else:
        new_snap = current
        old_snap = OverlaySnapshot(current, {k: v for k, v in old_over.items()}, "before (partially reconstructed)")
    return status, basis, old_snap, new_snap, mismatched


def _export_names_fn(new_facts, old_facts):
    def fn(path, name, ghost=False):
        f = new_facts.get(path)
        if f is None or name not in {s["name"] for s in f.get("symbols", [])}:
            f = old_facts.get(path) or f
        if not f:
            return set()
        if f.get("lang") == "python":
            return {name} if "." not in name else set()
        if f.get("lang") in ("js", "ts"):
            return {k for k, v in f.get("exports", {}).items() if v.get("local") == name}
        return set()
    return fn


def _short(nid):
    if nid.startswith(("sym:", "test:", "file:")):
        return nid.split(":", 1)[1]
    return nid


def _chain(report, graph, trav, nid):
    steps = []
    for idx, node, containment in trav.path_to(nid):
        if containment or idx is None:
            steps.append({"evidence": None, "reading": "%s is a member of %s" % (_short(trav.state[node]["prev"] or ""), _short(node))})
            continue
        eid = report.edge_evidence(graph, idx)
        e = graph.edges[idx]
        reading = "%s %s %s" % (_short(e["src"]), {"imports": "imports", "references": "references", "calls": "calls",
                                                    "exposes": "is served by", "configures": "is configured by",
                                                    "tests": "tests", "consumes": "consumes", "deploys": "deploys",
                                                    "depends_on": "depends on"}.get(e["kind"], e["kind"]), _short(e["dst"]))
        if e["certainty"] == "inferred":
            reading += " (inferred)"
        steps.append({"evidence": eid, "reading": clean_label(reading, 300)})
    return steps


# =============================================================================== analyze

def run_analyze(args, command="analyze"):
    rep = Report(command, getattr(args, "deterministic", False))
    budgets = Budgets(args.max_files, args.max_file_bytes, args.max_total_bytes, args.timeout)
    selector = _selector(args)
    root = RepoRoot(args.repo, args.allow_broad_root) if args.repo else None
    if root is None and selector != "diff_file":
        raise UsageError("--repo is required for this selector")
    excludes = list(args.exclude or [])
    cache = None
    if getattr(args, "cache_dir", None):
        from .cache import Cache
        cache = Cache(args.cache_dir)
        for w in cache.warnings:
            rep.warn("cache", w)
    caps = capabilities_dict(root)
    mode = caps["execution_mode"]
    git = None
    filediffs, problems = [], []
    old_snap = new_snap = None
    status = getattr(args, "change_status", None)
    basis = None
    base_sha = head_sha = None
    diff_sha = None
    proposal = None
    try:
        if selector in GIT_SELECTORS:
            if not git_available():
                rep.blocked("git is not available; use --files, --symbol, --diff-file or --proposal-file")
                return _blocked_result(rep, caps, selector, root)
            git = Git(root, timeout=min(args.timeout, 300))
            ok = git.preflight()
            for ev in git.events:
                rep.security_event(ev["kind"], ev["detail"], ev["action"])
            for note in git.notes:
                rep.limitations.append(note)
            if not ok:
                rep.blocked(git.blocked or "git preflight failed")
                return _blocked_result(rep, caps, selector, root)
            if selector in ("unstaged", "worktree") and git.worktree_blocked:
                if not args.trust_repo_config:
                    rep.blocked("working-tree comparison refused: %s. Commit-to-commit (--base/--head) and --staged are "
                                "unaffected; pass --trust-repo-config only if you trust this repository's configuration"
                                % git.worktree_blocked)
                    return _blocked_result(rep, caps, selector, root)
                rep.security_event("repo_config_trusted_by_user", "working-tree comparison allowed by --trust-repo-config "
                                   "despite: %s" % git.worktree_blocked, "allowed")
            listing = git.listed_files()
            if selector == "staged":
                text = git.diff("staged")
                old_snap = GitSnapshot(git, git.head, excludes, "HEAD") if git.head else EmptySnapshot("empty")
                new_snap = GitSnapshot(git, None, excludes, "index")
            elif selector == "unstaged":
                text = git.diff("unstaged")
                old_snap = GitSnapshot(git, None, excludes, "index")
                new_snap = FsSnapshot(root, listing, excludes, label="working tree")
            elif selector == "worktree":
                if git.head:
                    text = git.diff("worktree")
                    old_snap = GitSnapshot(git, git.head, excludes, "HEAD")
                else:
                    text = git.diff("staged") + git.diff("unstaged")
                    old_snap = EmptySnapshot("empty")
                new_snap = FsSnapshot(root, listing, excludes, label="working tree")
            else:
                base_sha = git.resolve_commit(args.base)
                if base_sha is None:
                    if git.shallow:
                        rep.blocked("base revision %r is not present in this shallow clone; deepen history "
                                    "(for example: git fetch --deepen=200, or --unshallow) and re-run. BlastRadius never "
                                    "fetches." % clean_label(args.base, 80))
                    else:
                        rep.blocked("base revision %r does not resolve to a commit" % clean_label(args.base, 80))
                    return _blocked_result(rep, caps, selector, root)
                head_sha = git.resolve_commit(args.head or "HEAD")
                if head_sha is None:
                    rep.blocked("head revision %r does not resolve to a commit" % clean_label(args.head or "HEAD", 80))
                    return _blocked_result(rep, caps, selector, root)
                if args.merge_base:
                    mb = git.merge_base(base_sha, head_sha)
                    if mb is None:
                        rep.blocked("no merge base between the base and head revisions (shallow history?)")
                        return _blocked_result(rep, caps, selector, root)
                    base_sha = mb
                text = git.diff("revs", base_sha, head_sha)
                old_snap = GitSnapshot(git, base_sha, excludes, "base " + base_sha[:12])
                new_snap = GitSnapshot(git, head_sha, excludes, "head " + head_sha[:12])
            if git.shallow:
                rep.limitations.append("shallow clone: history beyond the available commits is unknown")
            diff_text = decode_text(text)
            diff_sha = sha256_bytes(text)
            filediffs, problems = parse_unified_diff(diff_text)
            if git.prefix:
                for fd in filediffs:
                    if fd.old_path:
                        fd.old_path = git.to_root_rel(fd.old_path)
                    if fd.new_path:
                        fd.new_path = git.to_root_rel(fd.new_path)
                filediffs = [fd for fd in filediffs if fd.old_path or fd.new_path]
            if selector == "worktree":
                known = {fd.new_path for fd in filediffs}
                filediffs += _untracked_diffs([r for r in git.untracked() if r not in known])
            status = status or "implemented"
            basis = basis or {"staged": "staged changes (index versus HEAD)", "unstaged": "unstaged changes (working tree versus index)",
                              "worktree": "working tree including untracked files versus HEAD",
                              "revs": "committed changes between two revisions"}[selector]
            rep.inputs.append({"id": stable_id("I", "git", selector, base_sha, head_sha, diff_sha), "kind": "git_diff",
                               "ref": selector, "sha256": diff_sha, "provenance": "git (hardened, read-only)"})
        elif selector == "diff_file":
            data = _read_user_file(args.diff_file)
            diff_sha = sha256_bytes(data)
            filediffs, problems = parse_unified_diff(decode_text(data))
            rep.inputs.append({"id": stable_id("I", "diff", diff_sha), "kind": "diff_file",
                               "ref": os.path.basename(args.diff_file), "sha256": diff_sha, "provenance": "user-supplied file"})
            if root is None:
                return _restricted_result(rep, caps, filediffs, problems, args)
            current = _current_snapshot(root, excludes, rep)
            status, basis, old_snap, new_snap, mismatched = _detect_and_overlay(filediffs, current, root, getattr(args, "change_status", None))
            if mismatched:
                rep.partial("%d file(s) in the diff do not match the working tree in either direction" % len(mismatched))
                rep.warn("diff_mismatch", "diff hunks did not apply to: " + ", ".join(sorted(mismatched)[:10]))
        else:
            new_snap = _current_snapshot(root, excludes, rep)
            status = status or "proposed"
    except GitError as exc:
        rep.failed("git error: %s" % clean_label(str(exc), 300))
        return _blocked_result(rep, caps, selector, root, failed=True)
    finally:
        if git is not None:
            pass

    for kind, detail in problems:
        if kind == "unsafe_path":
            rep.security_event("unsafe_path_rejected", "diff entry skipped: %s" % detail, "blocked")
        else:
            rep.warn("diff_" + kind, detail)

    # ---------------------------------------------------------------- index and graphs
    new_index = build_index(new_snap, budgets, cache)
    for r in new_index.partial_reasons:
        rep.partial(r)
    rep.add_source("current" if old_snap is None else "after", new_index.texts, new_index.records)
    old_facts, old_texts, old_records = {}, {}, {}
    if old_snap is not None and filediffs:
        old_paths = sorted({fd.old_path for fd in filediffs if fd.old_path})
        contents = old_snap.read_many(old_paths, budgets.max_file_bytes, budgets.max_total_bytes)
        for p in old_paths:
            data, _reason = contents.get(p, (None, "missing"))
            if data is None:
                continue
            facts, text = index_single(p, data, cache)
            if facts is not None:
                old_facts[p] = facts
            if text is not None:
                old_texts[p] = text
            old_records[p] = {"size": len(data), "sha256": sha256_bytes(data), "status": "parsed" if facts else "no_adapter",
                              "adapter": None, "reason": None}
        rep.add_source("before", old_texts, old_records)
    if cache is not None:
        cache.flush()
    linker = Linker(new_index)
    graph = linker.build()
    if selector == "symbols":
        targets = [_symbol_arg(root, s) for s in args.symbol]
        cs, missing = chg.from_symbols(targets, graph, getattr(args, "symbol_change", "modify") or "modify")
        for rel, name in missing:
            close = sorted(n["name"] for n in graph.nodes.values() if n.get("path") == rel and n["kind"] in ("symbol", "test"))
            rep.warn("symbol_not_found", "%s::%s not found; symbols in that file: %s" % (rel, name, ", ".join(close[:15]) or "none"))
            rep.partial("symbol %s::%s not found" % (rel, name))
        if not cs.seeds:
            rep.blocked("none of the requested symbols exist in the analysed repository")
    elif selector == "files":
        rels = [root.user_path(p) for p in args.files]
        missing = [r for r in rels if r not in new_index.records]
        for r in missing:
            rep.warn("file_not_found", "%s is not present (or is excluded) in the analysed repository" % r)
        cs = chg.from_files([r for r in rels if r in new_index.records], new_index.facts, status or "proposed")
        if not cs.seeds:
            rep.blocked("none of the requested files exist in the analysed repository")
    elif selector == "proposal":
        from .proposal import match_proposal
        data = _read_user_file(args.proposal_file, 4 << 20)
        rep.inputs.append({"id": stable_id("I", "proposal", sha256_bytes(data)), "kind": "proposal_file",
                           "ref": os.path.basename(args.proposal_file), "sha256": sha256_bytes(data),
                           "provenance": "user-supplied natural-language proposal (matched lexically, not interpreted)"})
        proposal = match_proposal(decode_text(data), graph, new_index, rep)
        cs = proposal["changeset"]
        if not cs.seeds:
            rep.partial("no repository entity matched the proposal text exactly; see proposal.candidates")
    else:
        cs = chg.from_diff(selector, status or "unknown", basis or "", filediffs, old_facts, new_index.facts, old_texts,
                           new_index.texts)
    cs.status = status or cs.status
    changed_paths = cs.changed_paths()
    old_graph = None
    if old_snap is not None and filediffs:
        old_view_facts = dict(new_index.facts)
        old_view_records = dict(new_index.records)
        for fd in filediffs:
            if fd.new_path:
                old_view_facts.pop(fd.new_path, None)
                old_view_records.pop(fd.new_path, None)
        old_view_facts.update(old_facts)
        old_view_records.update(old_records)
        old_linker = Linker(IndexView(old_view_records, old_view_facts, old_texts, "before"))
        old_graph = old_linker.build()
        merge_ghosts(graph, old_graph, changed_paths)

    # ---------------------------------------------------------------- security scanning of changed content
    for f in cs.files:
        for rel, texts in ((f.get("path"), new_index.texts), (f.get("old_path") or f.get("path"), old_texts)):
            if rel and rel in texts:
                rep.scan_text(rel, texts[rel], whole_file=True)
    for fd in filediffs:
        rel = fd.new_path or fd.old_path
        lines = []
        for h in fd.hunks:
            ln = h.new_start
            for t, s in h.lines:
                if t == "+":
                    lines.append((ln, s))
                    ln += 1
                elif t == " ":
                    ln += 1
        rep.scan_changed_lines(rel, lines)

    # ---------------------------------------------------------------- traversal
    export_names = _export_names_fn(new_index.facts, old_facts)
    trav = Traversal(graph, export_names, max_depth=args.max_depth)
    trav.run(cs.seeds)
    if trav.depth_limited:
        rep.partial("impact traversal stopped at --max-depth %d; deeper dependents were not explored" % args.max_depth)
    if trav.node_limited:
        rep.partial("impact traversal node budget reached; results cover only part of the impact")
    missing_seeds = [s for s in cs.seeds if s.node not in graph.nodes]
    for s in missing_seeds[:20]:
        rep.warn("seed_not_in_graph", "changed entity %s has no node in the graph (unsupported or excluded file)" % s.node)
    return _finish(rep, args, caps, mode, root, git, selector, cs, graph, old_graph, trav, new_index, linker,
                   changed_paths, budgets, cache, diff_sha, base_sha, head_sha, problems, proposal, command, old_facts)


def _current_snapshot(root, excludes, rep):
    listing = None
    if git_available() and os.path.exists(os.path.join(root.real, ".git")):
        g = Git(root, timeout=120)
        try:
            if g.preflight():
                listing = g.listed_files()
                for ev in g.events:
                    rep.security_event(ev["kind"], ev["detail"], ev["action"])
            else:
                rep.limitations.append("git listing unavailable (%s); the directory was walked instead" % (g.blocked or "unknown"))
        except GitError as exc:
            rep.limitations.append("git listing failed (%s); the directory was walked instead" % clean_label(str(exc), 200))
            listing = None
        finally:
            g.close()
    return FsSnapshot(root, listing, excludes)


def _blocked_result(rep, caps, selector, root, failed=False):
    scope = {"command": rep.command, "repository": {"name": root.name if root else None}, "change": {"selector": selector}}
    env = rep.envelope(caps["execution_mode"], caps["capabilities"], scope, {"headline": rep.status_reasons[0] if rep.status_reasons else "blocked"},
                       {}, {"analyzed": {}, "skipped": [], "unsupported": [], "notes": []}, {"files_read": 0, "bytes_read": 0},
                       ("blocked", rep.command, selector))
    return Result(env, 4 if failed else 3)


def _restricted_result(rep, caps, filediffs, problems, args):
    rep.limitations.append("no repository supplied: only the diff itself was analysed; dependency impact needs --repo")
    rep.partial("impact analysis not performed without --repo")
    for kind, detail in problems:
        if kind == "unsafe_path":
            rep.security_event("unsafe_path_rejected", "diff entry skipped: %s" % detail, "blocked")
        else:
            rep.warn("diff_" + kind, detail)
    files = []
    for fd in filediffs:
        hints = sorted({h.section.strip() for h in fd.hunks if h.section.strip()})
        d = fd.to_dict()
        d["path"] = fd.new_path or fd.old_path
        d["section_hints"] = [clean_label(x, 120) for x in hints[:20]]
        files.append(d)
        lines = []
        for h in fd.hunks:
            ln = h.new_start
            for t, s in h.lines:
                if t == "+":
                    lines.append((ln, s))
                    ln += 1
                elif t == " ":
                    ln += 1
        rep.scan_changed_lines(d["path"], lines)
        rep.scan_text(d["path"], "\n".join(s for _, s in lines), whole_file=True)
    rep.action("Re-run with --repo <path> to compute dependents, tests and risk for these changes.",
               "restricted mode analyses only the supplied diff")
    summary = {"headline": "%d file(s) changed in the supplied diff; impact not computed (no repository)" % len(files),
               "change_status": getattr(args, "change_status", None) or "unknown", "changed_files": len(files)}
    scope = {"command": rep.command, "repository": None, "change": {"selector": "diff_file",
             "status": getattr(args, "change_status", None) or "unknown", "status_basis": "no repository to compare against"}}
    env = rep.envelope("restricted", caps["capabilities"], scope, summary,
                       {"changes": {"files": files, "symbols": [], "other": [],
                                    "notes": ["section hints come from hunk headers and are heuristic"]}},
                       {"analyzed": {"diff_files": len(files)}, "skipped": [], "unsupported": [], "notes": []},
                       {"files_read": 1, "bytes_read": 0}, ("restricted", [f["path"] for f in files]))
    return Result(env, 0)


def _finish(rep, args, caps, mode, root, git, selector, cs, graph, old_graph, trav, index, linker, changed_paths,
            budgets, cache, diff_sha, base_sha, head_sha, problems, proposal, command, old_facts=None):
    from .contracts import contract_drift
    from .sequencing import plan as sequencing_plan
    state = trav.state
    files_agg = aggregate_files(graph, state, changed_paths)
    external = external_consumers(graph, state, index.facts, linker)
    for sym in cs.symbols:
        sym["evidence"] = [rep.node_evidence(graph, sym["node"])] if sym["node"] in graph.nodes else []
    for o in cs.other:
        o["evidence"] = [rep.node_evidence(graph, o["node"])] if o["node"] in graph.nodes else []
    contracts = contract_drift(graph, cs, old_facts or {}, index.facts, rep)
    # ---------------------------------------------------------------- uncertainties in scope
    uncertain = []
    for u in linker.uncertain:
        scope_node = file_id(u["path"]) if u["scope"] == "<module>" else linker.scope_node.get((u["path"], u["scope"]))
        if scope_node in state or u["path"] in changed_paths:
            ev = rep.add_evidence("dynamic_construct", u["path"], u["line"], {"reason": u["kind"], "node": scope_node})
            uncertain.append({"kind": u["kind"], "path": u["path"], "line": u["line"], "scope": u["scope"],
                              "detail": u["detail"], "evidence": ev})
    impacted_paths = set(files_agg) | changed_paths
    for u in linker.unresolved:
        if u["path"] in impacted_paths:
            ev = rep.add_evidence("unresolved_import", u["path"], u["line"], {"reason": u["reason"]})
            uncertain.append({"kind": "unresolved_import", "path": u["path"], "line": u["line"], "scope": u["scope"],
                              "detail": "%s (%s)" % (clean_label(u["spec"], 120), u["reason"]), "evidence": ev})
    inferred_used = sum(1 for nid, st in state.items() if st.get("via") is not None and graph.edges[st["via"]]["certainty"] == "inferred")
    # ---------------------------------------------------------------- tests, risk
    tests = analyze_tests(graph, trav, cs, index.facts, index.records, args.critical or [], rep)
    risk = assess(graph, trav, cs, files_agg, tests, external, uncertain, args.critical or [], rep, contracts=contracts)
    sequencing = sequencing_plan(graph, cs, contracts, files_agg, external, state)
    # ---------------------------------------------------------------- impact sections
    impact_files = []
    for path in sorted(files_agg, key=lambda p: ({"direct": 0, "transitive": 1, "potential_runtime": 2}[files_agg[p]["class"]],
                                                 files_agg[p]["depth"], p)):
        a = files_agg[path]
        chain = _chain(rep, graph, trav, a["best"])
        syms = sorted({graph.nodes[n]["name"] for n in a["nodes"] if graph.nodes[n]["kind"] in ("symbol", "test", "route")})
        impact_files.append({"path": path, "class": a["class"], "depth": a["depth"], "mode": a["mode"], "test": a["test"],
                             "symbols": syms[:30], "reason": "; ".join(s["reading"] for s in chain)[:600],
                             "evidence": [s["evidence"] for s in chain if s["evidence"]]})
    impact_nodes = []
    for nid in sorted(state, key=lambda n: (state[n]["depth"], n))[:3000]:
        st = state[nid]
        node = graph.nodes.get(nid)
        if node is None:
            continue
        via = rep.edge_evidence(graph, st["via"]) if st.get("via") is not None else None
        impact_nodes.append({"node": nid, "kind": node["kind"], "name": clean_label(node["name"]), "path": node.get("path"),
                             "line": node.get("line"), "class": classify(st), "depth": st["depth"], "mode": st["mode"],
                             "ghost": bool(node["attrs"].get("ghost")) or None, "evidence": [via] if via else []})
    counts = {"direct": 0, "transitive": 0, "potential_runtime": 0}
    for a in files_agg.values():
        counts[a["class"]] += 1
    ext_out = []
    for x in external:
        ext_out.append(dict(x, evidence=[rep.node_evidence(graph, x["node"])]))
    _findings(rep, graph, trav, cs, files_agg, tests, external, uncertain, risk, contracts)
    # ---------------------------------------------------------------- coverage
    by_lang = {}
    for rel, f in index.facts.items():
        by_lang[f.get("lang", "?")] = by_lang.get(f.get("lang", "?"), 0) + 1
    unsupported = {}
    for rel, rec in index.records.items():
        if rec.get("status") == "no_adapter":
            ext = os.path.splitext(rel)[1].lower() or "(none)"
            unsupported[ext] = unsupported.get(ext, 0) + 1
    notes = list(linker.notes) + sorted(linker.js.notes) + cs.notes
    if index.parse_errors:
        notes.append("%d file(s) could not be fully parsed; facts for them are partial (see coverage.parse_errors)" % len(index.parse_errors))
    notes.append("JavaScript/TypeScript analysis is token-based and heuristic; Python analysis uses the ast module")
    notes.append("impact classes: direct and transitive follow observed static edges; potential_runtime needs at least one "
                 "inferred or runtime edge")
    coverage = {
        "analyzed": {"files_listed": len(index.records), "files_parsed": len(index.facts), "by_language": dict(sorted(by_lang.items())),
                     "graph": graph.stats()},
        "skipped": index.coverage_summary(),
        "unsupported": [{"extension": k, "files": v} for k, v in sorted(unsupported.items(), key=lambda x: (-x[1], x[0]))[:15]],
        "parse_errors": index.parse_errors[:50],
        "notes": notes,
    }
    if cache is not None:
        coverage["cache"] = cache.report(index.cache_stats)
    # ---------------------------------------------------------------- summary
    n_imp = sum(counts.values())
    headline = "%s change touching %d file(s) and %d symbol(s): %d direct, %d transitive and %d potential runtime file(s) " \
               "affected; risk band %s (%d points, prioritization aid)" % (
                   cs.status, len(cs.files), len(cs.symbols), counts["direct"], counts["transitive"],
                   counts["potential_runtime"], risk["band"], risk["points"])
    summary = {
        "headline": headline,
        "change_status": cs.status,
        "risk_band": risk["band"],
        "risk_points": risk["points"],
        "changed_files": len(cs.files),
        "changed_symbols": len(cs.symbols),
        "other_changes": len(cs.other),
        "impacted_files": dict(counts, total=n_imp),
        "external_consumer_surfaces": len(ext_out),
        "tests": {"associated": len(tests["associated"]), "may_need_updating": len(tests["may_need_updating"]),
                  "untested_critical": len(tests["untested_critical"])},
        "uncertainties": len(uncertain),
        "contract_changes": {k: sum(1 for c in contracts if c["compatibility"] == k)
                             for k in ("breaking", "potentially_breaking", "compatible", "informational")},
        "inferred_edges_on_paths": inferred_used,
        "security_events": len(rep.security_events),
    }
    if proposal is not None:
        summary["proposal_candidates"] = len(proposal["candidates"])
    scope = {
        "command": command,
        "repository": {"name": root.name if root else None, "fingerprint": index.fingerprint(),
                       "vcs": "git" if git else ("git" if root and os.path.exists(os.path.join(root.real, ".git")) else "none"),
                       "head": git.head if git else None, "subdirectory": (git.prefix.rstrip("/") or None) if git else None,
                       "shallow": git.shallow if git else None},
        "change": {"selector": selector, "status": cs.status, "status_basis": cs.status_basis, "base": base_sha,
                   "head": head_sha},
        "options": {"max_depth": args.max_depth, "critical": list(args.critical or []), "exclude": list(args.exclude or []),
                    "budgets": budgets.as_dict(), "cache": bool(cache), "trust_repo_config": bool(args.trust_repo_config)},
    }
    sections = {
        "changes": {"files": cs.files, "symbols": cs.symbols, "other": cs.other, "notes": cs.notes},
        "impact": {"files": impact_files, "nodes": impact_nodes, "external_consumer": ext_out, "counts": counts,
                   "max_depth": args.max_depth, "depth_limited": trav.depth_limited},
        "uncertainties": uncertain,
        "tests": tests,
        "risk": risk,
        "contracts": contracts,
        "sequencing": sequencing,
    }
    if old_graph is not None:
        from .delta import graph_delta
        sections["graph_delta"] = graph_delta(old_graph, graph, changed_paths, rep)
    if proposal is not None:
        sections["proposal"] = {"candidates": proposal["candidates"], "method": "deterministic lexical matching",
                                "note": "Candidates are lexical matches, not an interpretation of the proposal. Confirm the "
                                        "targets and re-run with --symbol or --files for a precise report."}
    resources = {"files_read": index.files_read, "bytes_read": index.bytes_read,
                 "git_commands": git.commands_run if git else 0, "graph_nodes": len(graph.nodes), "graph_edges": len(graph.edges)}
    if git is not None:
        git.close()
    run_key = (command, selector, diff_sha, base_sha, head_sha, index.fingerprint(), sorted(map(str, args.symbol or [])),
               sorted(map(str, args.files or [])), args.max_depth)
    env = rep.envelope(mode, caps["capabilities"], scope, summary, sections, coverage, resources, run_key)
    exit_code = 0
    fail_on = getattr(args, "fail_on", None)
    if fail_on:
        from .risk import band_rank
        if band_rank(risk["band"]) >= band_rank(fail_on):
            exit_code = 1
    if env["status"]["state"] == "blocked":
        exit_code = 3
    return Result(env, exit_code)


def _findings(rep, graph, trav, cs, files_agg, tests, external, uncertain, risk, contracts=()):
    state = trav.state
    for c in [c for c in contracts if c["compatibility"] == "breaking" and c["category"] != "function_signature"][:20]:
        rep.finding("contract_change", "%s contract change on %s: %s" % (c["category"].replace("_", " "), c["subject"],
                                                                          c["description"]),
                    "high", "derived", "ast" if c["support"] == "supported" else "heuristic",
                    "high" if c["support"] == "supported" else "medium",
                    "compared parsed before and after structure" if c["support"] == "supported"
                    else "compared token- or regex-derived structure", c["evidence"], {"contract": c["id"]})
    for s in cs.seeds:
        if s.mode != "broken" or s.node not in graph.nodes:
            continue
        pairs = [(u, idx) for u, idx in trav.direct_dependents(s.node, "broken") if not state.get(u, {}).get("seed")]
        dependents = sorted({u for u, _ in pairs})
        if not dependents:
            continue
        ev = [rep.edge_evidence(graph, idx) for _u, idx in pairs[:6]]
        rep.finding("broken_reference", "%s was %s but %d dependent(s) still refer to it" % (
            _short(s.node), s.reason.replace("_", " "), len(dependents)), "high", "derived", "graph_traversal",
            "high", "observed static edges from unchanged code to the removed or renamed entity", ev,
            {"node": s.node, "dependents": sorted(dependents)[:20]})
    for s in cs.seeds:
        if s.reason not in ("signature_changed", "signature_change_proposed") or s.node not in graph.nodes:
            continue
        pairs = [(u, idx) for u, idx in trav.direct_dependents(s.node, "symbol") if not state.get(u, {}).get("seed")]
        callers = sorted({u for u, _ in pairs})
        node = graph.nodes[s.node]
        method = "ast" if node.get("path", "").endswith(".py") else "heuristic"
        ev = [rep.node_evidence(graph, s.node)] + [rep.edge_evidence(graph, idx) for _u, idx in pairs[:5]]
        rep.finding("contract_change", "Signature of %s changed; %d direct dependent(s) may need updating" % (
            _short(s.node), len(callers)), "high" if callers else "medium", "derived", method,
            "high" if method == "ast" else "medium",
            "signatures compared from parsed definitions" if method == "ast" else "parameter text compared token by token",
            ev, {"node": s.node, "callers": sorted(callers)[:20]})
    for u in tests["untested_critical"][:20]:
        rep.finding("test_gap", "No discoverable test reaches %s (%s)" % (_short(u["node"]), ", ".join(u["why"])), "medium",
                    "derived", "graph_traversal", "medium",
                    "no test node or test file depends on it within six hops; tests outside the repository are unknown",
                    [rep.node_evidence(graph, u["node"])], {"node": u["node"]})
    for x in external[:20]:
        rep.finding("external_consumer", "%s %s is a public surface in the impact set; external consumers cannot be "
                    "verified locally" % (x["surface"].replace("_", " "), clean_label(x["export"] or "", 80)), "medium",
                    "derived", "manifest_and_route_analysis", "low", "consumers outside this repository are not visible",
                    [rep.node_evidence(graph, x["node"])], {"node": x["node"], "package": x.get("package")})
    runtime = [nid for nid, st in state.items() if st["phase"] == 2 and not st.get("seed")]
    if runtime:
        ev = [rep.edge_evidence(graph, state[n]["via"]) for n in sorted(runtime)[:6] if state[n].get("via") is not None]
        rep.finding("runtime_coupling", "%d node(s) are reachable only through inferred or runtime links (environment, "
                    "configuration, database, HTTP or dynamic imports)" % len(runtime), "medium", "derived", "heuristic",
                    "medium", "links come from name, path or string matching rather than resolved imports", ev,
                    {"nodes": sorted(runtime)[:30]})
    if uncertain:
        rep.finding("uncertainty", "%d dynamic, reflective or unresolved construct(s) in changed or impacted code limit "
                    "the completeness of this analysis" % len(uncertain), "low", "observed", "ast_and_tokens", "high",
                    "constructs were observed in source; their runtime targets are unknown",
                    [u["evidence"] for u in uncertain[:8]], {"kinds": sorted({u["kind"] for u in uncertain})})
    for o in cs.other:
        if o["kind"] == "db_entity" and (o.get("destructive") or o["change"] in ("drop_table", "removed")):
            rep.finding("data_integrity", "Destructive schema change on %s (%s)" % (clean_label(o["key"], 80), o["change"]),
                        "high", "observed", "sql_ddl", "medium", "DDL statements parsed with regular expressions",
                        o.get("evidence") or [], {"node": o["node"]})
    band = risk["band"]
    sev = {"low": "info", "moderate": "low", "elevated": "medium", "high": "high"}[band]
    top = sorted(risk["factors"], key=lambda f: -f["points"])[:3]
    rep.finding("risk_summary", "Risk band %s (%d of %d points): main factors %s" % (
        band, risk["points"], risk["max_points"], ", ".join("%s=%d" % (f["factor"], f["points"]) for f in top)),
        sev, "derived", "rubric", "medium", "rubric %s applied to static evidence; not a probability" % risk["rubric_version"],
        [e for f in top for e in f["evidence"][:2]], {"band": band, "points": risk["points"]})
    if tests["suggested_commands"]:
        rep.action("Run the suggested targeted tests: " + "; ".join(c["command"] for c in tests["suggested_commands"]
                                                                       if c.get("command"))[:400],
                   "tests linked to the impact set; running them executes repository code", requires_authorization=True)
    if tests["untested_critical"]:
        rep.action("Add or locate tests for the untested critical nodes listed under tests.untested_critical.",
                   "no discoverable test reaches them")
    if any(f["category"] == "broken_reference" for f in rep.findings):
        rep.action("Update or remove the remaining references to removed or renamed code before merging.",
                   "observed edges still point at entities that no longer exist")
    if cs.status == "proposed" and cs.selector == "proposal":
        rep.action("Confirm the candidate targets and re-run with --symbol PATH::NAME or --files for a precise report.",
                   "proposal matching is lexical")


# =============================================================================== symbols / graph

def build_current(args, rep):
    root = RepoRoot(args.repo, args.allow_broad_root)
    budgets = Budgets(args.max_files, args.max_file_bytes, args.max_total_bytes, args.timeout)
    cache = None
    if getattr(args, "cache_dir", None):
        from .cache import Cache
        cache = Cache(args.cache_dir)
    snap = _current_snapshot(root, list(args.exclude or []), rep)
    index = build_index(snap, budgets, cache)
    if cache is not None:
        cache.flush()
    for r in index.partial_reasons:
        rep.partial(r)
    rep.add_source("current", index.texts, index.records)
    linker = Linker(index)
    graph = linker.build()
    return root, budgets, index, linker, graph, cache


def run_symbols(args):
    rep = Report("symbols", args.deterministic)
    root, budgets, index, linker, graph, cache = build_current(args, rep)
    q = args.query.strip()
    ql = q.lower()
    hits = []
    for nid, node in graph.nodes.items():
        if node["kind"] in ("file",) and not (ql in (node.get("path") or "").lower()):
            continue
        name = node["name"] or ""
        last = name.split(".")[-1].lower()
        score = None
        if name == q or last == q.lower() and name.split(".")[-1] == q:
            score = 0
        elif last == ql or name.lower() == ql:
            score = 1
        elif last.startswith(ql):
            score = 2
        elif ql in name.lower() or (node["kind"] == "file" and ql in (node.get("path") or "").lower()):
            score = 3
        if score is None:
            continue
        deps = set()
        for idx in graph.inc.get(nid, ()):
            e = graph.edges[idx]
            if e["kind"] != "defines":
                p = graph.nodes.get(e["src"], {}).get("path")
                if p and p != node.get("path"):
                    deps.add(p)
        hits.append((score, nid, node, len(deps)))
    hits.sort(key=lambda h: (h[0], -h[3], h[1]))
    results = []
    for score, nid, node, ndeps in hits[:args.limit]:
        results.append({"node": nid, "kind": node["kind"], "name": clean_label(node["name"]), "path": node.get("path"),
                        "line": node.get("line"), "match": ["exact", "exact_case_insensitive", "prefix", "substring"][score],
                        "exported": node["attrs"].get("exported"), "symbol_kind": node["attrs"].get("symbol_kind"),
                        "dependent_files": ndeps, "evidence": [rep.node_evidence(graph, nid)],
                        "target_argument": ("%s::%s" % (node["path"], node["name"])) if node["kind"] in ("symbol", "test") else None})
    caps = capabilities_dict(root)
    summary = {"headline": "%d match(es) for %r" % (len(results), clean_label(q, 80)), "matches": len(results),
               "truncated": len(hits) > args.limit}
    scope = {"command": "symbols", "repository": {"name": root.name, "fingerprint": index.fingerprint()},
             "query": clean_label(q, 120)}
    coverage = {"analyzed": {"files_listed": len(index.records), "files_parsed": len(index.facts)},
                "skipped": index.coverage_summary(), "unsupported": [], "notes": []}
    env = rep.envelope(caps["execution_mode"], caps["capabilities"], scope, summary, {"symbols": results}, coverage,
                       {"files_read": index.files_read, "bytes_read": index.bytes_read}, ("symbols", q, index.fingerprint()))
    return Result(env, 0)


def run_graph(args):
    rep = Report("graph", args.deterministic)
    root, budgets, index, linker, graph, cache = build_current(args, rep)
    caps = capabilities_dict(root)
    exported = graph.export()
    summary = {"headline": "graph with %d nodes and %d edges" % (len(graph.nodes), len(graph.edges)),
               "nodes": len(graph.nodes), "edges": len(graph.edges)}
    scope = {"command": "graph", "repository": {"name": root.name, "fingerprint": index.fingerprint()}}
    coverage = {"analyzed": {"files_listed": len(index.records), "files_parsed": len(index.facts), "graph": graph.stats()},
                "skipped": index.coverage_summary(), "unsupported": [], "notes": sorted(linker.notes),
                "unresolved_imports": len(linker.unresolved)}
    if cache is not None:
        coverage["cache"] = cache.report(index.cache_stats)
    sections = {"graph": {"nodes": exported["nodes"], "edges": exported["edges"], "stats": exported["stats"],
                          "unresolved": linker.unresolved[:5000], "direction": "edges point from dependent to dependency"}}
    env = rep.envelope(caps["execution_mode"], caps["capabilities"], scope, summary, sections, coverage,
                       {"files_read": index.files_read, "bytes_read": index.bytes_read}, ("graph", index.fingerprint()))
    return Result(env, 0)
