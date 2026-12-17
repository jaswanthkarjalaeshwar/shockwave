"""Command-line interface. Exit codes: 0 report produced, 1 --fail-on gate failed, 2 usage
error, 3 blocked (boundary or missing capability, report still emitted), 4 failed."""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback

from . import __version__
from .util import BoundaryError, UsageError, atomic_write_text, check_output_path


def _common(p, budgets=True):
    p.add_argument("--repo", help="repository root to analyse (explicit; never inferred)")
    p.add_argument("--format", choices=("markdown", "json"), default="markdown", help="stdout format (default markdown)")
    p.add_argument("--json-out", help="write the JSON report to this path (atomic; refuses to overwrite)")
    p.add_argument("--md-out", help="write the Markdown report to this path (atomic; refuses to overwrite)")
    p.add_argument("--overwrite", action="store_true", help="allow --json-out/--md-out to replace existing files")
    p.add_argument("--detail", choices=("summary", "full"), default="summary", help="Markdown detail level")
    p.add_argument("--deterministic", action="store_true", help="fixed timestamps and input-derived run id")
    p.add_argument("--debug", action="store_true", help="print stack traces on internal errors")
    p.add_argument("--allow-broad-root", action="store_true", help="allow a home directory or filesystem root as --repo")
    p.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="exclude paths (repeatable)")
    p.add_argument("--cache-dir", help="opt-in fact cache directory (never inside the repository unless you say so)")
    if budgets:
        p.add_argument("--max-files", type=int, default=20000, help="maximum files to parse (default 20000)")
        p.add_argument("--max-file-bytes", type=int, default=1 << 20, help="per-file byte cap (default 1 MiB)")
        p.add_argument("--max-total-bytes", type=int, default=128 << 20, help="total byte cap (default 128 MiB)")
        p.add_argument("--timeout", type=float, default=300.0, help="time budget in seconds (default 300)")


def _analysis(p):
    p.add_argument("--max-depth", type=int, default=25, help="maximum traversal depth (default 25)")
    p.add_argument("--critical", action="append", default=[], metavar="GLOB", help="mark paths as critical (repeatable)")
    p.add_argument("--fail-on", choices=("low", "moderate", "elevated", "high"),
                   help="exit 1 when the risk band is at or above this band")
    p.add_argument("--trust-repo-config", action="store_true",
                   help="accept a git directory redirected outside the repository (filter drivers never run either way)")
    p.add_argument("--change-status", choices=("proposed", "implemented"), help="override the detected change status")
    p.add_argument("--symbol-change", choices=("modify", "signature", "remove"), default="modify",
                   help="kind of proposed change for --symbol/--target (default modify)")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="blast_radius.py",
        description="BlastRadius: deterministic change-impact analysis (what could break, why, how far, what to test).")
    parser.add_argument("--version", action="version", version="blast-radius " + __version__)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser("capabilities", help="report Python/git availability and the resulting execution mode (JSON)")
    p.add_argument("--repo", help="optional repository to evaluate the execution mode for")
    p.add_argument("--allow-broad-root", action="store_true")

    p = sub.add_parser("analyze", help="impact report for a change")
    _common(p)
    _analysis(p)
    sel = p.add_argument_group("change selector (exactly one)")
    sel.add_argument("--staged", action="store_true", help="staged changes (index vs HEAD)")
    sel.add_argument("--unstaged", action="store_true", help="unstaged changes (working tree vs index)")
    sel.add_argument("--worktree", action="store_true", help="working tree incl. untracked files vs HEAD")
    sel.add_argument("--base", metavar="REV", help="compare REV to --head (default HEAD)")
    sel.add_argument("--head", metavar="REV", help="head revision for --base")
    sel.add_argument("--merge-base", action="store_true", help="with --base: compare from the merge base (PR semantics)")
    sel.add_argument("--diff-file", metavar="PATH", help="unified diff file (for example a saved PR diff)")
    sel.add_argument("--files", nargs="+", metavar="PATH", help="proposed edits to these files")
    sel.add_argument("--symbol", nargs="+", metavar="PATH::NAME", help="proposed edits to these symbols")
    sel.add_argument("--proposal-file", metavar="PATH", help="natural-language proposal (lexical target matching)")

    p = sub.add_parser("dependents", help="what depends on a file or symbol")
    _common(p)
    _analysis(p)
    p.add_argument("--target", required=True, nargs="+", metavar="PATH[::SYMBOL]", help="file or symbol to inspect")

    p = sub.add_parser("symbols", help="map a name to definitions, routes, env vars, tables and files")
    _common(p)
    p.add_argument("--query", required=True, help="name to search for")
    p.add_argument("--limit", type=int, default=50)

    p = sub.add_parser("graph", help="export the typed dependency graph")
    _common(p)

    p = sub.add_parser("compare-options", help="compare alternative implementations supplied as diff files")
    _common(p)
    _analysis(p)
    p.add_argument("--option", action="append", required=True, metavar="NAME=DIFF_FILE",
                   help="an alternative implementation as a unified diff (repeat for each option, at least two)")
    return parser


def _emit(report, args):
    from .render_md import render
    text_json = json.dumps(report, indent=2, sort_keys=False, ensure_ascii=False) + "\n"
    outs = [p for p in (getattr(args, "json_out", None), getattr(args, "md_out", None)) if p]
    if len(outs) == 2 and os.path.abspath(outs[0]) == os.path.abspath(outs[1]):
        raise UsageError("--json-out and --md-out must be different files")
    for p in outs:
        check_output_path(p, args.overwrite)
    if getattr(args, "json_out", None):
        atomic_write_text(args.json_out, text_json, overwrite=args.overwrite)
    if getattr(args, "md_out", None):
        atomic_write_text(args.md_out, render(report, args.detail), overwrite=args.overwrite)
    if getattr(args, "format", "markdown") == "json":
        sys.stdout.write(text_json)
    else:
        sys.stdout.write(render(report, getattr(args, "detail", "summary")))
    sys.stdout.flush()


def _boundary_report(args, message):
    from .report import Report
    from .commands import capabilities_dict
    rep = Report(args.command or "unknown", getattr(args, "deterministic", False))
    rep.blocked(message)
    rep.security_event("boundary_refused", message, "blocked")
    caps = capabilities_dict(None)
    return rep.envelope("restricted", caps["capabilities"], {"command": args.command}, {"headline": message}, {},
                        {"analyzed": {}, "skipped": [], "unsupported": [], "notes": []}, {"files_read": 0, "bytes_read": 0},
                        ("boundary", message))


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if not args.command:
        parser.print_help(sys.stderr)
        return 2
    try:
        if args.command == "capabilities":
            from .commands import capabilities_dict
            from .fsguard import RepoRoot
            root = RepoRoot(args.repo, args.allow_broad_root) if args.repo else None
            sys.stdout.write(json.dumps(capabilities_dict(root), indent=2) + "\n")
            return 0
        for name in ("max_files", "max_depth", "limit", "max_file_bytes", "max_total_bytes"):
            if getattr(args, name, 1) is not None and getattr(args, name, 1) < 1:
                raise UsageError("--%s must be at least 1" % name.replace("_", "-"))
        if getattr(args, "timeout", 1) is not None and getattr(args, "timeout", 1) <= 0:
            raise UsageError("--timeout must be greater than 0")
        from . import commands
        if args.command == "analyze":
            result = commands.run_analyze(args)
        elif args.command == "dependents":
            args.files = None
            args.symbol = None
            targets = list(args.target)
            sym = [t for t in targets if "::" in t]
            fil = [t for t in targets if "::" not in t]
            if sym and fil:
                raise UsageError("--target values must be all files or all PATH::SYMBOL")
            args.symbol = sym or None
            args.files = fil or None
            for name in ("staged", "unstaged", "worktree", "base", "head", "diff_file", "proposal_file"):
                setattr(args, name, None)
            args.merge_base = False
            result = commands.run_analyze(args, command="dependents")
        elif args.command == "symbols":
            result = commands.run_symbols(args)
        elif args.command == "graph":
            result = commands.run_graph(args)
        elif args.command == "compare-options":
            from .compare import run_compare
            result = run_compare(args)
        else:
            raise UsageError("unknown command")
        _emit(result.report, args)
        return result.exit_code
    except UsageError as exc:
        sys.stderr.write("blast-radius: usage error: %s\n" % exc)
        return 2
    except BoundaryError as exc:
        report = _boundary_report(args, str(exc))
        try:
            _emit(report, args)
        except (UsageError, OSError):
            pass
        sys.stderr.write("blast-radius: blocked: %s\n" % exc)
        return 3
    except KeyboardInterrupt:
        sys.stderr.write("blast-radius: interrupted\n")
        return 4
    except Exception as exc:  # noqa: BLE001 - last-resort failure report
        if getattr(args, "debug", False):
            traceback.print_exc()
        sys.stderr.write("blast-radius: internal error (%s); re-run with --debug for details\n" % type(exc).__name__)
        return 4
