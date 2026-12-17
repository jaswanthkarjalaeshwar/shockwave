"""Report envelope, evidence registry, findings and security events.

Evidence entries quote at most 240 sanitized characters of the analysed source and are
always marked untrusted. Instruction-like text found in quoted source or changed files is
recorded as a security event with action ``ignored``; it never alters behaviour.
"""

from __future__ import annotations

import time
import uuid

from . import SCHEMA_VERSION, TOOL_NAME, __version__
from .graph import EDGE_READING
from .sanitize import clean_label, detect_instructions, excerpt, hidden_kinds
from .util import deterministic_epoch, iso_utc, sha256_text, stable_id


class Report:
    def __init__(self, command, deterministic=False):
        self.command = command
        self.deterministic = deterministic
        self.started = time.time()
        self.t0 = time.monotonic()
        self.evidence = {}
        self.findings = []
        self.warnings = []
        self.security_events = []
        self._sec_keys = set()
        self.inputs = []
        self.next_actions = []
        self.unresolved_questions = []
        self.limitations = []
        self.status_reasons = []
        self.state = "complete"
        self.sources = []  # [(label, texts dict, records dict)]
        self._split = {}

    # ------------------------------------------------------------------ sources
    def add_source(self, label, texts, records):
        self.sources.append((label, texts, records))

    def _line(self, path, line, previous=False):
        order = self.sources if not previous else list(reversed(self.sources))
        for label, texts, records in order:
            text = texts.get(path)
            if text is None:
                continue
            key = (label, path)
            lines = self._split.get(key)
            if lines is None:
                lines = text.split("\n")
                self._split[key] = lines
            if line and 0 < line <= len(lines):
                return lines[line - 1], (records.get(path) or {}).get("sha256"), label
            return "", (records.get(path) or {}).get("sha256"), label
        return None, None, None

    # ------------------------------------------------------------------ evidence
    def add_evidence(self, kind, path, line, details, previous=False, end=None, text=None):
        line_text, sha, label = (text, None, None) if text is not None else self._line(path, line, previous)
        key_details = {k: v for k, v in details.items() if k in ("src", "dst", "kind", "rule", "node", "change", "reason")}
        eid = stable_id("E", kind, path, line, key_details)
        if eid in self.evidence:
            return eid
        ex = excerpt(line_text) if line_text is not None else None
        ev = {"id": eid, "kind": kind, "source": {"path": path, "state": label}, "lines": {"start": line, "end": end or line},
              "excerpt": ex, "sha256": sha, "details": details}
        self.evidence[eid] = ev
        if line_text:
            self.scan_text(path, line_text, line, eid)
        return eid

    def edge_evidence(self, graph, idx, previous=False):
        if idx is None:
            return None
        e = graph.edges[idx]
        prov = e["provenance"]
        reading = "%s %s %s" % (clean_label(e["src"]), EDGE_READING.get(e["kind"], e["kind"]), clean_label(e["dst"]))
        details = {"src": e["src"], "dst": e["dst"], "kind": e["kind"], "certainty": e["certainty"],
                   "rule": prov["rule"], "adapter": prov["adapter"], "reading": reading}
        previous = previous or bool(e["attrs"].get("previous_state"))
        if previous:
            details["previous_state"] = True
        return self.add_evidence("edge", prov["path"], prov["line"], details, previous=previous)

    def node_evidence(self, graph, nid):
        node = graph.nodes.get(nid)
        if node is None:
            return None
        path = node.get("path")
        details = {"node": nid, "node_kind": node["kind"], "name": clean_label(node["name"])}
        if node["attrs"].get("ghost"):
            details["previous_state"] = True
        if not path:
            return self.add_evidence("node", None, None, details, text="")
        return self.add_evidence("definition", path, node.get("line"), details, previous=bool(node["attrs"].get("ghost")),
                                 end=node.get("end"))

    # ------------------------------------------------------------------ security
    def security_event(self, kind, detail, action, evidence=None, key=None):
        k = key or (kind, detail)
        if k in self._sec_keys:
            return
        self._sec_keys.add(k)
        sid = stable_id("S", kind, detail)
        self.security_events.append({"id": sid, "kind": kind, "detail": clean_label(detail, 300), "action": action,
                                     "evidence": [e for e in (evidence or []) if e]})

    def scan_text(self, path, text, base_line=1, eid=None, whole_file=False):
        hits = detect_instructions(text, max_hits=10)
        for lineno, rule, raw in hits:
            ln = (base_line or 1) + lineno - 1 if not whole_file else lineno
            ev = eid
            if ev is None or whole_file:
                ev = self.add_evidence("untrusted_text", path, ln, {"rule": rule, "reason": "instruction_like"},
                                       text=raw)
            kind = "hidden_characters_observed" if rule.startswith("hidden_characters") else "untrusted_instruction_observed"
            self.security_event(kind, "%s:%s matched %s; treated as data and not followed" % (path, ln, rule), "ignored",
                                [ev], key=(kind, path, ln))

    def scan_changed_lines(self, path, lines_with_numbers):
        for ln, text in lines_with_numbers:
            kinds = hidden_kinds(text)
            if kinds:
                ev = self.add_evidence("changed_line", path, ln, {"reason": "hidden_characters"}, text=text)
                self.security_event("hidden_characters_observed",
                                    "%s:%s contains %s in a changed line (possible Trojan Source)" % (path, ln, "+".join(kinds)),
                                    "flagged", [ev], key=("hidden", path, ln))

    # ------------------------------------------------------------------ findings etc.
    def warn(self, code, message):
        if not any(w["code"] == code and w["message"] == message for w in self.warnings):
            self.warnings.append({"code": code, "message": clean_label(message, 400)})

    def partial(self, reason):
        if self.state == "complete":
            self.state = "partial"
        if reason not in self.status_reasons:
            self.status_reasons.append(reason)

    def blocked(self, reason):
        self.state = "blocked"
        if reason not in self.status_reasons:
            self.status_reasons.append(reason)

    def failed(self, reason):
        self.state = "failed"
        if reason not in self.status_reasons:
            self.status_reasons.append(reason)

    def finding(self, category, title, severity, basis, method, level, level_basis, evidence, details=None):
        fid = stable_id("F", category, title, sorted(e for e in evidence if e))
        if any(f["id"] == fid for f in self.findings):
            return fid
        self.findings.append({"id": fid, "category": category, "title": clean_label(title, 300), "severity": severity,
                              "basis": basis, "method": method, "confidence": {"level": level, "basis": level_basis},
                              "evidence": sorted(set(e for e in evidence if e)), "details": details or {}})
        return fid

    def action(self, text, rationale, requires_authorization=False):
        aid = stable_id("A", text)
        if not any(a["id"] == aid for a in self.next_actions):
            self.next_actions.append({"id": aid, "kind": "advisory", "text": text, "rationale": rationale,
                                      "requires_authorization": requires_authorization})

    # ------------------------------------------------------------------ envelope
    def envelope(self, mode, capabilities, scope, summary, sections, coverage, resources, run_key):
        if self.deterministic:
            epoch = deterministic_epoch()
            started = finished = iso_utc(epoch)
            run_id = "R-" + sha256_text(repr(run_key))[:12]
            elapsed = None
        else:
            started = iso_utc(self.started)
            finished = iso_utc(time.time())
            run_id = "R-" + uuid.uuid4().hex[:12]
            elapsed = int((time.monotonic() - self.t0) * 1000)
        resources = dict(resources)
        resources["elapsed_ms"] = elapsed
        order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
        env = {
            "schema": TOOL_NAME + ".report",
            "schema_version": SCHEMA_VERSION,
            "tool": {"name": TOOL_NAME, "version": __version__},
            "run": {"id": run_id, "started_at": started, "finished_at": finished, "deterministic": self.deterministic,
                    "command": self.command},
            "status": {"state": self.state, "reasons": self.status_reasons},
            "execution": {"mode": mode, "capabilities": capabilities, "limitations": self.limitations},
            "scope": scope,
            "inputs": self.inputs,
            "summary": summary,
            "findings": sorted(self.findings, key=lambda f: (order.get(f["severity"], 9), f["category"], f["id"])),
            "evidence": [self.evidence[k] for k in sorted(self.evidence)],
            "coverage": coverage,
            "unresolved_questions": self.unresolved_questions,
            "warnings": self.warnings,
            "security_events": sorted(self.security_events, key=lambda s: s["id"]),
            "resources": resources,
            "next_actions": self.next_actions,
        }
        env.update(sections)
        return env
