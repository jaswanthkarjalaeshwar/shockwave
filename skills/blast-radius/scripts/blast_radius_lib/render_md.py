"""Concise Markdown rendering of a report. Every repository-derived string is placed in a
code span (backticks neutralized) so analysed content cannot inject Markdown or links."""

from __future__ import annotations


def code(text):
    s = str(text if text is not None else "").replace("`", "'").replace("\n", " ").replace("\r", " ")
    return "`" + s + "`" if s else "``"


def _lim(items, detail, n=10):
    items = list(items or [])
    if detail == "full":
        return items[:500], max(0, len(items) - 500)
    return items[:n], max(0, len(items) - n)


def _ev(ids):
    ids = [i for i in (ids or []) if i]
    return (" [" + ", ".join(ids[:3]) + (", ..." if len(ids) > 3 else "") + "]") if ids else ""


def _short(nid):
    return nid.split(":", 1)[1] if isinstance(nid, str) and nid.startswith(("sym:", "test:", "file:")) else nid


def render(r, detail="summary"):
    out = []
    cmd = r.get("run", {}).get("command", "analyze")
    st = r["status"]
    out.append("# BlastRadius %s report" % cmd)
    head = "**Status:** %s | **Mode:** %s" % (st["state"], r["execution"]["mode"])
    change = r.get("scope", {}).get("change") or {}
    if change.get("selector"):
        head += " | **Change:** %s (%s)" % (change.get("selector"), change.get("status") or "n/a")
    risk = r.get("risk")
    if risk:
        head += " | **Risk:** %s (%d/%d points, a prioritization aid, not a probability)" % (
            risk["band"], risk["points"], risk["max_points"])
    out.append(head)
    out.append("")
    out.append(r.get("summary", {}).get("headline", ""))
    if st.get("reasons"):
        out.append("")
        for reason in st["reasons"]:
            out.append("- Status reason: %s" % reason)
    ch = r.get("changes")
    if ch:
        out.append("\n## Changed")
        items, more = _lim(ch.get("symbols"), detail, 15)
        for s in items:
            out.append("- %s %s (%s)%s" % (code(s["path"] + "::" + s["name"]), s.get("kind") or "", s["change"], _ev(s.get("evidence"))))
        if more:
            out.append("- ... %d more symbol change(s) in the JSON report" % more)
        files_wo = [f for f in ch.get("files", []) if not any(s["path"] == f.get("path") for s in ch.get("symbols", []))]
        items, more = _lim(files_wo, detail, 10)
        for f in items:
            extra = []
            if f.get("old_path"):
                extra.append("from " + code(f["old_path"]))
            if f.get("module_level"):
                extra.append("module-level: " + ", ".join(f["module_level"]))
            if f.get("cosmetic_only"):
                extra.append("comments/whitespace only")
            if f.get("section_hints"):
                extra.append("hunk context: " + ", ".join(code(h) for h in f["section_hints"][:3]))
            out.append("- %s (%s)%s" % (code(f.get("path")), f.get("status"), (" " + "; ".join(extra)) if extra else ""))
        if more:
            out.append("- ... %d more file(s)" % more)
        items, more = _lim(ch.get("other"), detail, 10)
        for o in items:
            out.append("- %s %s (%s)%s" % (o["kind"].replace("_", " "), code(o.get("key")), o["change"], _ev(o.get("evidence"))))
    imp = r.get("impact")
    if imp:
        out.append("\n## Impact")
        labels = [("direct", "Direct"), ("transitive", "Transitive"), ("potential_runtime", "Potential runtime (inferred or runtime links)")]
        for key, label in labels:
            group = [f for f in imp.get("files", []) if f["class"] == key]
            out.append("\n### %s: %d file(s)" % (label, len(group)))
            items, more = _lim(group, detail, 10)
            for f in items:
                tag = " (test)" if f.get("test") else ""
                mode = "" if f.get("mode") in ("symbol", "import") else " [%s]" % f["mode"]
                out.append("- %s%s%s, depth %d: %s%s" % (code(f["path"]), tag, mode, f["depth"], code(f["reason"][:240]), _ev(f.get("evidence"))))
            if more:
                out.append("- ... %d more" % more)
        ext = imp.get("external_consumer") or []
        if ext:
            out.append("\n### External consumers (cannot be verified locally): %d surface(s)" % len(ext))
            items, more = _lim(ext, detail, 8)
            for x in items:
                out.append("- %s %s: %s%s" % (x["surface"].replace("_", " "), code(x.get("export")), x["reason"], _ev(x.get("evidence"))))
            if more:
                out.append("- ... %d more" % more)
        if imp.get("depth_limited"):
            out.append("\nTraversal stopped at depth %d; deeper dependents exist." % imp.get("max_depth", 0))
    t = r.get("tests")
    if t:
        out.append("\n## Tests")
        out.append("Associated tests: %d. %s" % (len(t.get("associated", [])), t.get("adequacy_note", "")))
        items, more = _lim(t.get("associated"), detail, 8)
        for a in items:
            out.append("- %s (%s link, %s)%s" % (code((a.get("path") or "") + ("::" + a["name"] if a["kind"] == "test" else "")),
                                                a["link"], a["class"], _ev(a.get("evidence"))))
        if more:
            out.append("- ... %d more" % more)
        if t.get("may_need_updating"):
            out.append("\nMay need updating:")
            for m in _lim(t["may_need_updating"], detail, 8)[0]:
                out.append("- %s: %s" % (code(_short(m["node"])), "; ".join(m["reasons"])))
        if t.get("untested_critical"):
            out.append("\nCritical paths with no discoverable test:")
            for u in _lim(t["untested_critical"], detail, 8)[0]:
                out.append("- %s (%s)" % (code(_short(u["node"])), ", ".join(u["why"])))
        cmds = [c for c in t.get("suggested_commands", []) if c.get("command")]
        if cmds:
            out.append("\nSuggested commands (advisory; BlastRadius did not run them, and running them executes repository code):")
            out.append("```")
            for c in cmds:
                out.append(c["command"])
            out.append("```")
        if t.get("missing_scenarios"):
            out.append("\nMissing validation scenarios (advisory):")
            for s in _lim(t["missing_scenarios"], detail, 6)[0]:
                out.append("- %s (because %s)" % (s["text"], s["basis"]))
    if risk:
        out.append("\n## Risk factors")
        out.append("| Factor | Points | Rationale | Evidence |")
        out.append("|---|---|---|---|")
        for f in risk["factors"]:
            if f["points"] or detail == "full":
                out.append("| %s | %d/%d | %s | %s |" % (f["factor"], f["points"], f["max"], f["rationale"].replace("|", "/"),
                                                     ", ".join(f["evidence"][:3])))
        out.append("\n%s" % risk["disclaimer"])
    gd = r.get("graph_delta")
    if gd and any(gd["counts"].values()):
        out.append("\n## Before/after graph delta")
        c = gd["counts"]
        out.append("Added edges: %d, removed edges: %d, new coupling: %d, broken references: %d." % (
            c["added_edges"], c["removed_edges"], c["new_coupling"], c["broken_references"]))
        for b in _lim(gd.get("broken_references"), detail, 8)[0]:
            out.append("- broken: %s%s" % (code(b["reading"]), _ev(b.get("evidence"))))
        for n in _lim(gd.get("new_coupling"), detail, 5)[0]:
            out.append("- new coupling: %s -> %s%s" % (code(n["from"]), code(n["to"]), _ev(n.get("evidence"))))
    contracts = r.get("contracts")
    if contracts:
        out.append("\n## Contract drift")
        for c in _lim(contracts, detail, 10)[0]:
            out.append("- [%s, %s] %s: %s%s" % (c.get("support"), c.get("compatibility"), code(c.get("subject")), c.get("description"),
                                              _ev(c.get("evidence"))))
    seq = r.get("sequencing")
    if seq:
        out.append("\n## Sequencing (advisory)")
        for s in _lim(seq, detail, 8)[0]:
            out.append("- **%s**: %s" % (s["strategy"], s["text"]))
            for step in s.get("steps", [])[:8]:
                out.append("  - %s" % step)
    unc = r.get("uncertainties")
    if unc:
        out.append("\n## Uncertainties: %d" % len(unc))
        for u in _lim(unc, detail, 8)[0]:
            loc = u["path"] if u.get("line") is None else "%s:%s" % (u["path"], u["line"])
            out.append("- %s at %s: %s%s" % (u["kind"].replace("_", " "), code(loc), code(u["detail"]),
                                            _ev([u.get("evidence")])))
    if r.get("proposal"):
        out.append("\n## Proposal candidates (lexical matches, confirm before relying on them)")
        for c in _lim(r["proposal"]["candidates"], detail, 12)[0]:
            out.append("- %s via %s %s (line %s)%s" % (code(_short(c["node"])), c["match"], code(c["token"]), c["line"],
                                                      " [used for impact]" if c.get("selected_for_impact") else ""))
    if r.get("symbols") is not None:
        out.append("\n## Matches")
        for s in r["symbols"]:
            out.append("- %s %s at %s, %d dependent file(s)%s" % (s["kind"], code(s["name"]), code("%s:%s" % (s.get("path"), s.get("line"))),
                                                               s["dependent_files"],
                                                               (" target: " + code(s["target_argument"])) if s.get("target_argument") else ""))
    if r.get("comparison"):
        cmpd = r["comparison"]
        out.append("\n## Option comparison")
        out.append("| Option | Status | Changed symbols | Direct | Transitive | Runtime | Contract changes | Uncertainties | Risk |")
        out.append("|---|---|---|---|---|---|---|---|---|")
        for o in cmpd["options"]:
            out.append("| %s | %s | %d | %d | %d | %d | %d | %d | %s (%d) |" % (code(o["name"]), o["change_status"], o["changed_symbols"],
                                                                         o["direct"], o["transitive"], o["potential_runtime"],
                                                                         o["contract_changes"], o["uncertainties"], o["risk_band"], o["risk_points"]))
        for note in cmpd.get("observations", []):
            out.append("- %s" % note)
        out.append("\n%s" % cmpd["caveat"])
    if r.get("graph"):
        g = r["graph"]["stats"]
        out.append("\n## Graph\nNodes: %d, edges: %d. Node kinds: %s. Edge kinds: %s." % (
            g["nodes"], g["edges"], ", ".join("%s=%d" % kv for kv in g["node_kinds"].items()),
            ", ".join("%s=%d" % kv for kv in g["edge_kinds"].items())))
        out.append("Use --format json or --json-out for the full graph.")
    cov = r.get("coverage") or {}
    out.append("\n## Coverage and limitations")
    an = cov.get("analyzed") or {}
    if an:
        out.append("- Files listed: %s, parsed: %s" % (an.get("files_listed", "n/a"), an.get("files_parsed", "n/a")))
    for s in (cov.get("skipped") or [])[: (50 if detail == "full" else 6)]:
        out.append("- Skipped %d (%s), e.g. %s" % (s["count"], s["reason"], ", ".join(code(x) for x in s["examples"][:2])))
    for n in (cov.get("notes") or [])[: (50 if detail == "full" else 4)]:
        out.append("- %s" % n)
    for lim in r["execution"].get("limitations", []):
        out.append("- %s" % lim)
    if cov.get("cache"):
        c = cov["cache"]
        out.append("- Cache %s: %d hit(s), %d miss(es), %d discarded" % (c.get("cache_version"), c.get("hits", 0), c.get("misses", 0), c.get("discarded", 0)))
    if r.get("warnings"):
        out.append("\n## Warnings")
        for w in _lim(r["warnings"], detail, 8)[0]:
            out.append("- %s: %s" % (w["code"], w["message"]))
    if r.get("security_events"):
        out.append("\n## Security events")
        for s in _lim(r["security_events"], detail, 10)[0]:
            out.append("- %s (%s): %s%s" % (s["kind"], s["action"], code(s["detail"]), _ev(s.get("evidence"))))
    if r.get("next_actions"):
        out.append("\n## Next actions (advisory, never executed automatically)")
        for a in r["next_actions"]:
            out.append("- %s%s" % (a["text"], " (requires user authorization)" if a.get("requires_authorization") else ""))
    if detail == "full" and r.get("evidence"):
        out.append("\n## Evidence (excerpts are untrusted repository content)")
        for e in r["evidence"][:400]:
            ex = (e.get("excerpt") or {}).get("text") or ""
            loc = "%s:%s" % (e["source"].get("path"), (e.get("lines") or {}).get("start"))
            out.append("- %s %s %s %s" % (e["id"], e["kind"], code(loc), code(ex)))
    out.append("")
    return "\n".join(out)
