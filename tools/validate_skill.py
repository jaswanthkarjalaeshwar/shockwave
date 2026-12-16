"""Validate skills/<name>/SKILL.md against the Agent Skills specification checks used by the
reference validator (skills-ref): allowed keys, name rules, length limits, metadata types,
plus repository rules: referenced relative paths exist, body size budget.

Usage: python tools/validate_skill.py [skills/blast-radius]
"""

import os
import re
import sys
import unicodedata

ALLOWED = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def parse_frontmatter(text):
    if not text.startswith("---"):
        raise ValueError("SKILL.md must start with YAML frontmatter (---)")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise ValueError("SKILL.md frontmatter not properly closed with ---")
    data, current = {}, None
    for raw in parts[1].splitlines():
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        if raw.startswith((" ", "\t")):
            if current is None or not isinstance(data.get(current), dict):
                raise ValueError("unexpected indentation: %r" % raw)
            m = re.match(r"^\s+([A-Za-z0-9_.\-]+):\s*(.*)$", raw)
            if not m:
                raise ValueError("invalid nested line: %r" % raw)
            data[current][m.group(1)] = _scalar(m.group(2))
            continue
        m = re.match(r"^([A-Za-z0-9_\-]+):\s*(.*)$", raw)
        if not m:
            raise ValueError("invalid frontmatter line: %r" % raw)
        key, value = m.group(1), m.group(2)
        if key in data:
            raise ValueError("duplicate key %s" % key)
        if value.startswith(("[", "{", "&", "*", "!")):
            raise ValueError("flow style, anchors and tags are not portable (key %s)" % key)
        data[key] = {} if value == "" else _scalar(value)
        current = key
    return data, parts[2]


def _scalar(value):
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    return v


def validate(skill_dir):
    errors, warnings = [], []
    path = os.path.join(skill_dir, "SKILL.md")
    if not os.path.isfile(path):
        return ["Missing required file: SKILL.md"], warnings
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    try:
        fm, body = parse_frontmatter(text)
    except ValueError as exc:
        return [str(exc)], warnings
    extra = set(fm) - ALLOWED
    if extra:
        errors.append("Unexpected fields in frontmatter: %s" % sorted(extra))
    for req in ("name", "description"):
        if req not in fm:
            errors.append("Missing required field in frontmatter: %s" % req)
    name = unicodedata.normalize("NFKC", str(fm.get("name", "")).strip())
    if not name:
        errors.append("Field 'name' must be a non-empty string")
    else:
        if len(name) > 64:
            errors.append("Skill name exceeds 64 characters")
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
            errors.append("Skill name must match ^[a-z0-9]+(-[a-z0-9]+)*$ (ASCII lowercase, digits, single hyphens)")
        if unicodedata.normalize("NFKC", os.path.basename(os.path.abspath(skill_dir))) != name:
            errors.append("Directory name must match skill name '%s'" % name)
    desc = str(fm.get("description", "")).strip()
    if not desc:
        errors.append("Field 'description' must be a non-empty string")
    elif len(desc) > 1024:
        errors.append("Description exceeds 1024 character limit (%d chars)" % len(desc))
    if "compatibility" in fm:
        if not isinstance(fm["compatibility"], str) or not fm["compatibility"].strip():
            errors.append("Field 'compatibility' must be a non-empty string")
        elif len(fm["compatibility"]) > 500:
            errors.append("Compatibility exceeds 500 character limit")
    if "metadata" in fm and not (isinstance(fm["metadata"], dict) and all(isinstance(v, str) for v in fm["metadata"].values())):
        errors.append("metadata must be a map of string keys to string values")
    if "allowed-tools" in fm:
        warnings.append("allowed-tools is only honoured by Claude Code; omit it for portability")
    lines = body.count("\n")
    if lines > 500:
        errors.append("SKILL.md body exceeds 500 lines (%d)" % lines)
    elif lines > 200:
        warnings.append("SKILL.md body is %d lines; target is under 200" % lines)
    approx_tokens = len(body) / 4
    if approx_tokens > 5000:
        errors.append("SKILL.md body is about %d tokens; limit 5000" % approx_tokens)
    elif approx_tokens > 2500:
        warnings.append("SKILL.md body is about %d tokens; target about 2000" % approx_tokens)
    refs = set(re.findall(r"\]\(([^)#\s]+)\)", body))
    refs |= set(re.findall(r"`((?:references|scripts|assets)/[^`\s]+)`", body))
    for ref in sorted(refs):
        if re.match(r"^[a-z]+://", ref):
            continue
        rel = ref.replace("<skill-dir>/", "")
        if ".." in rel.split("/"):
            errors.append("reference escapes the skill directory: %s" % ref)
            continue
        if rel.count("/") > 1 and rel.startswith("references/"):
            errors.append("reference nested more than one level deep: %s" % ref)
        if not os.path.exists(os.path.join(skill_dir, *rel.split("/"))):
            errors.append("referenced file does not exist: %s" % ref)
    if "CLAUDE_SKILL_DIR" in body:
        warnings.append("${CLAUDE_SKILL_DIR} only works in Claude Code")
    for tool_name in ("Bash tool", "Read tool", "PowerShell tool"):
        if tool_name in body:
            warnings.append("platform-specific tool name in body: %s" % tool_name)
    return errors, warnings


def main(argv):
    targets = argv[1:] or [os.path.join(REPO, "skills", d) for d in sorted(os.listdir(os.path.join(REPO, "skills")))]
    failed = False
    for t in targets:
        errors, warnings = validate(t)
        for w in warnings:
            print("WARN  %s: %s" % (os.path.basename(t), w))
        for e in errors:
            print("ERROR %s: %s" % (os.path.basename(t), e))
        print("%s: %s" % (os.path.basename(t), "valid" if not errors else "INVALID"))
        failed = failed or bool(errors)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
