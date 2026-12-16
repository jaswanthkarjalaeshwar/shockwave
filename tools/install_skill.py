"""Install (copy) skills/blast-radius into an agent's skill directory. Prints the plan; changes
nothing without --yes. Never edits agent configuration. Refuses to replace a different existing
skill unless --force.

Usage:
  python tools/install_skill.py --agent claude-code --scope user            # show the plan
  python tools/install_skill.py --agent codex --scope project --project-dir . --yes
  python tools/install_skill.py --agent claude-code --scope user --uninstall --yes

Targets: claude-code  project .claude/skills/   user ~/.claude/skills/
         codex        project .agents/skills/   user ~/.agents/skills/
         opencode     project .opencode/skills/ user ~/.config/opencode/skills/
(OpenCode also reads .claude/skills and .agents/skills. Claude Code plus Codex needs two copies.)
"""

import argparse
import filecmp
import os
import shutil
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "blast-radius"
SRC = os.path.join(REPO, "skills", NAME)
TARGETS = {
    ("claude-code", "project"): (".claude", "skills"), ("claude-code", "user"): (".claude", "skills"),
    ("codex", "project"): (".agents", "skills"), ("codex", "user"): (".agents", "skills"),
    ("opencode", "project"): (".opencode", "skills"), ("opencode", "user"): (".config", "opencode", "skills"),
}


def target_dir(agent, scope, project_dir):
    base = os.path.abspath(project_dir) if scope == "project" else os.path.expanduser("~")
    return os.path.join(base, *TARGETS[(agent, scope)], NAME)


def same_tree(a, b):
    cmp = filecmp.dircmp(a, b, ignore=["__pycache__"])
    if cmp.left_only or cmp.right_only or cmp.diff_files or cmp.funny_files:
        return False
    return all(same_tree(os.path.join(a, d), os.path.join(b, d)) for d in cmp.common_dirs)


def is_our_skill(path):
    md = os.path.join(path, "SKILL.md")
    try:
        with open(md, encoding="utf-8") as fh:
            head = fh.read(400)
    except OSError:
        return False
    return "name: " + NAME in head


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", required=True, choices=["claude-code", "codex", "opencode"])
    ap.add_argument("--scope", required=True, choices=["project", "user"])
    ap.add_argument("--project-dir", default=".")
    ap.add_argument("--yes", action="store_true", help="perform the plan")
    ap.add_argument("--force", action="store_true", help="replace an existing different copy")
    ap.add_argument("--uninstall", action="store_true", help="remove an installed copy of this skill")
    args = ap.parse_args()
    dst = target_dir(args.agent, args.scope, args.project_dir)
    if os.path.islink(dst):
        print("refusing: %s is a symlink" % dst)
        return 3
    if args.uninstall:
        if not os.path.isdir(dst):
            print("nothing to remove at %s" % dst)
            return 0
        if not is_our_skill(dst):
            print("refusing: %s does not contain the %s skill" % (dst, NAME))
            return 3
        print("plan: remove %s" % dst)
        if not args.yes:
            print("dry run; pass --yes to remove")
            return 0
        shutil.rmtree(dst)
        print("removed %s" % dst)
        return 0
    exists = os.path.exists(dst)
    if exists and not os.path.isdir(dst):
        print("refusing: %s exists and is not a directory" % dst)
        return 3
    if exists and same_tree(SRC, dst):
        print("already installed and identical: %s" % dst)
        return 0
    if exists and not args.force:
        print("refusing: a different %s already exists at %s (use --force to replace it)" % (NAME, dst))
        return 3
    print("plan: copy %s -> %s%s" % (SRC, dst, " (replacing existing copy)" if exists else ""))
    print("no agent configuration will be modified")
    if not args.yes:
        print("dry run; pass --yes to install")
        return 0
    staging = dst + ".installing"
    if os.path.exists(staging):
        shutil.rmtree(staging)
    shutil.copytree(SRC, staging, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if exists:
        shutil.rmtree(dst)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.replace(staging, dst)
    print("installed %s" % dst)
    return 0


if __name__ == "__main__":
    sys.exit(main())
