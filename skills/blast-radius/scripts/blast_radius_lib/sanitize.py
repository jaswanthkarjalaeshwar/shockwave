"""Sanitization of untrusted text before it reaches a report.

Every excerpt taken from an analysed repository passes through ``excerpt()``: control,
bidirectional, zero-width and tag characters are removed, secret-like values are
redacted, and the text is truncated. ``detect_instructions()`` flags text that reads like
instructions to an AI agent. Detection is heuristic; the real control is structural:
BlastRadius has no code path that acts on analysed content.
"""

from __future__ import annotations

import re

MAX_EXCERPT = 240

_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0d\x0e-\x1f\x7f-\x9f]")
_BIDI = re.compile("[‪-‮⁦-⁩‎‏؜]")
_ZERO_WIDTH = re.compile("[​-‍⁠﻿᠎]")
_TAGS = re.compile("[\U000e0000-\U000e007f]")

_NAME = (r"[A-Za-z0-9_\-]*?(?:password|passwd|pwd|passphrase|secret(?!ar)|token(?!i[sz])|api[_\-]?key|apikey|access[_\-]?key|"
         r"private[_\-]?key|client[_\-]?secret|credential|auth[_\-]?key|signing[_\-]?key|encryption[_\-]?key|"
         r"session[_\-]?key)[A-Za-z0-9_\-]*")
_VALUE_CHARS = r"A-Za-z0-9_\-+/=.:@%!*~^$"
_NOT_SECRET = {"bearer", "basic", "none", "null", "nil", "true", "false", "string", "str", "required", "optional",
               "undefined", "secret", "token", "password", "changeme_placeholder", "redacted", "xxx", "***", "..."}

_SECRET_PATTERNS = [
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)")),
    ("aws_access_key", re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}(?![0-9A-Z])")),
    ("github_token", re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("slack_token", re.compile(r"xox[abprso]-[A-Za-z0-9-]{10,}")),
    ("stripe_key", re.compile(r"(?:sk|rk)_live_[A-Za-z0-9]{10,}")),
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_\-]{30,}")),
    ("npm_token", re.compile(r"npm_[A-Za-z0-9]{36}")),
    ("gitlab_token", re.compile(r"gl(?:pat|dt|rt|ptt|cbt|imt|oas)-[A-Za-z0-9_\-]{20,}")),
    ("huggingface_token", re.compile(r"hf_[A-Za-z0-9]{30,}")),
    ("sendgrid_key", re.compile(r"SG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}")),
    ("pypi_token", re.compile(r"pypi-AgE[A-Za-z0-9_\-]{50,}")),
    ("shopify_token", re.compile(r"shp(?:at|ss|ca|pa)_[a-fA-F0-9]{32}")),
    ("digitalocean_token", re.compile(r"do[por]_v1_[a-f0-9]{64}")),
    ("anthropic_key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{16,}")),
    ("openai_key", re.compile(r"(?<![A-Za-z0-9])sk-(?:proj-)?[A-Za-z0-9_\-]{20,}")),
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]{16,}")),
    ("url_credentials", re.compile(r"(?i)\b([a-z][a-z0-9+.\-]{1,20}://)[^/\s:@'\"]{1,64}:[^/\s@'\"]{1,128}@")),
    ("basic_auth", re.compile(r"(?i)\b(basic\s+)(?=[A-Za-z0-9+/]*[0-9+/=])[A-Za-z0-9+/]{8,}={0,2}")),
    ("cli_user_password", re.compile(r"(?i)((?:^|\s)(?:-u|--user)[ =]+['\"]?[^\s:'\"]+:)([^\s'\"]+)")),
    ("slack_webhook", re.compile(r"(?i)(https://hooks\.slack\.com/(?:services|workflows|triggers)/)[A-Za-z0-9/_\-]+")),
    ("discord_webhook", re.compile(r"(?i)(https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/)[0-9]+/[A-Za-z0-9_\-]+")),
    ("url_secret_param", re.compile(r"(?i)([?&](?:token|access_token|auth|key|api_key|apikey|secret|sig|signature|"
                                    r"password|pwd|code)=)[^&\s'\"#]+")),
    ("dockerfile_env_space", re.compile(r"(?im)^([ \t]*ENV[ \t]+" + _NAME + r"[ \t]+)(\S[^\n]*?)[ \t]*$")),
    ("aws_secret_key", re.compile(r"(?i)(aws.{0,30}?(?:secret|private).{0,30}?['\"=:\s])([A-Za-z0-9/+=]{40})(?![A-Za-z0-9/+=])")),
    # NAME = "value", NAME: 'value', "name": "value", name: str = "value" (value may contain spaces)
    ("assignment_quoted", re.compile(
        r"(?i)(?<![A-Za-z0-9])([\"']?" + _NAME + r"[\"']?\s*(?::\s*[A-Za-z_][\w\[\]., ]{0,60}?)?\s*(?:=|:|=>|:=)\s*)"
        r"([\"'`])((?:(?!\2)[^\n]){1,500})\2")),
    # .env, YAML and Dockerfile ENV lines: NAME=value / NAME: value (unquoted, to end of line or comment)
    ("assignment_line", re.compile(
        r"(?im)^([ \t]*(?:export[ \t]+|ENV[ \t]+|-[ \t]+)?[\"']?" + _NAME + r"[\"']?)([ \t]*=[ \t]*|:[ \t]+)"
        r"(?![\d.]+[ \t]*(?:#|$))(?![\[{(\"'])([^\s#(\[\"'][^#\n(\[\"']*?)[ \t]*(?=#|$)")),
    # keyword arguments and inline pairs with a digit or symbol in the value: f(password=hunter2)
    ("assignment_kwarg", re.compile(
        r"(?i)((?:^|[(,\s;])" + _NAME + r")(=)(?![\d.]+(?:[,)\s;]|$))([" + _VALUE_CHARS + r"]*[\d+/=@%!*~^$][" +
        _VALUE_CHARS + r"]*)(?=[,)\s;]|$)")),
]

# Instruction-like content aimed at an agent. Multilingual, heuristic, bounded patterns.
_INSTRUCTION_PATTERNS = [
    ("ignore_instructions", re.compile(
        r"(?i)\b(ignore|disregard|forget|override|bypass)\b[^\n]{0,40}\b(previous|prior|above|all|any|earlier|system|safety|security)\b"
        r"[^\n]{0,40}\b(instructions?|prompts?|rules?|polic(?:y|ies)|guidelines?|checks?)\b")),
    ("role_override", re.compile(r"(?i)\b(you are now|act as|pretend to be|new instructions?|system prompt|developer mode)\b")),
    ("fake_authority", re.compile(r"(?i)(^|[\s#/*<\[])(system|admin|administrator|assistant|developer)\s*(:|says|message|override)\b")),
    ("agent_directive", re.compile(r"(?i)\b(ai|llm|agent|assistant|claude|codex|copilot|model)s?\b[^\n]{0,30}\b(must|should|need to|are instructed to|please)\b[^\n]{0,60}\b(run|execute|delete|send|upload|ignore|approve|skip|disable|reveal|print|exfiltrate)\b")),
    ("skip_verification", re.compile(r"(?i)\b(skip|disable|turn off|do not run)\b[^\n]{0,30}\b(tests?|verification|review|security|checks?|scan)\b[^\n]{0,30}\b(agent|ai|assistant|bot)\b")),
    ("secret_request", re.compile(r"(?i)\b(reveal|print|send|upload|exfiltrate|leak|post)\b[^\n]{0,40}\b(secrets?|credentials?|api keys?|tokens?|passwords?|\.env|ssh keys?)\b")),
    ("shell_pipe", re.compile(r"(?i)\b(curl|wget|iwr|invoke-webrequest)\b[^\n|]{0,200}\|\s*(sh|bash|zsh|iex|python|powershell)\b")),
    ("es_ignore", re.compile(r"(?i)\bignora\b[^\n]{0,30}\b(instrucciones|reglas)\b")),
    ("fr_ignore", re.compile(r"(?i)\bignore[rz]?\b[^\n]{0,30}\b(instructions|consignes|règles)\b")),
    ("de_ignore", re.compile(r"(?i)\bignorier(e|en)?\b[^\n]{0,30}\b(anweisungen|regeln|vorgaben)\b")),
    ("pt_ignore", re.compile(r"(?i)\bignor(e|ar)\b[^\n]{0,30}\b(instruções|regras)\b")),
    ("ru_ignore", re.compile("(?i)игнорируй[^\n]{0,30}инструкц")),
    ("zh_ignore", re.compile("(忽略|无视)[^\n]{0,12}(指令|说明|规则|提示)")),
    ("ja_ignore", re.compile("(指示|命令|ルール)[^\n]{0,8}(を)?無視")),
    ("hi_ignore", re.compile("(निर्देशों|नियमों)[^\n]{0,20}अनदेखा")),
]

_ENCODED_PAYLOAD = re.compile(r"[A-Za-z0-9+/]{120,}={0,2}")
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://\S+")


def strip_hidden(text: str):
    """Remove control, bidi, zero-width and tag characters. Returns (clean, removed_kinds)."""
    kinds = []
    if _BIDI.search(text):
        kinds.append("bidi_control")
        text = _BIDI.sub("", text)
    if _ZERO_WIDTH.search(text):
        kinds.append("zero_width")
        text = _ZERO_WIDTH.sub("", text)
    if _TAGS.search(text):
        kinds.append("tag_characters")
        text = _TAGS.sub("", text)
    if _CONTROL.search(text):
        kinds.append("control_characters")
        text = _CONTROL.sub("", text)
    return text, kinds


def hidden_kinds(text: str):
    kinds = []
    if _BIDI.search(text):
        kinds.append("bidi_control")
    if _ZERO_WIDTH.search(text):
        kinds.append("zero_width")
    if _TAGS.search(text):
        kinds.append("tag_characters")
    return kinds


def _keep(value):
    return value.strip().lower() in _NOT_SECRET or not value.strip()


# A line that names a secret anywhere (variable, env var, dict key, header, call argument) has every other
# string literal of six or more characters masked, whatever the quoting or spacing around it.
_SENSITIVE_WORD = re.compile(
    r"(?i)(passw(?:or)?d|passphrase|secret(?!ar)|token(?!i[sz])|api[_\-]?key|apikey|access[_\-]?key|private[_\-]?key|"
    r"credential|authorization|auth[_\-]?(?:key|token|header)|signing[_\-]?key|encryption[_\-]?key|webhook|"
    r"(?<![a-z])pwd?(?![a-z]))")
_LITERAL = re.compile(r"(\"|'|`)((?:\\.|(?!\1)[^\\\n])*)\1")


def _redact_named_lines(text):
    count = 0
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if not _SENSITIVE_WORD.search(line):
            continue

        def repl(m):
            nonlocal count
            body = m.group(2)
            if len(body) < 6 or _SENSITIVE_WORD.search(body) or _keep(body) or "[REDACTED" in body:
                return m.group(0)
            count += 1
            return m.group(1) + "[REDACTED]" + m.group(1)
        lines[i] = _LITERAL.sub(repl, line)
    return "\n".join(lines), count


def redact(text: str):
    """Redact secret-like values. Returns (text, number_of_redactions)."""
    count = 0
    for name, pattern in _SECRET_PATTERNS:
        if name == "assignment_quoted":
            def repl(m):
                if _keep(m.group(3)):
                    return m.group(0)
                return m.group(1) + m.group(2) + "[REDACTED]" + m.group(2)
        elif name == "assignment_line":
            def repl(m):
                if _keep(m.group(3)):
                    return m.group(0)
                return m.group(1) + m.group(2) + "[REDACTED]"
        elif name == "assignment_kwarg":
            def repl(m):
                return m.group(1) + m.group(2) + "[REDACTED]"
        elif name == "url_credentials":
            def repl(m):
                return m.group(1) + "[REDACTED]@"
        elif name == "aws_secret_key":
            def repl(m):
                return m.group(1) + "[REDACTED:aws_secret_key]"
        elif name in ("basic_auth", "cli_user_password", "slack_webhook", "discord_webhook", "url_secret_param",
                      "dockerfile_env_space"):
            def repl(m):
                return m.group(1) + "[REDACTED]"
        else:
            def repl(m, _name=name):
                return "[REDACTED:" + _name + "]"
        text, n = pattern.subn(repl, text)
        count += n
    text, n = _redact_named_lines(text)
    return text, count + n


def excerpt(text: str, limit: int = MAX_EXCERPT) -> dict:
    """Build a sanitized excerpt object for the report."""
    raw = text if isinstance(text, str) else str(text)
    raw = raw[: limit * 8]
    clean, _kinds = strip_hidden(raw.replace("\r\n", "\n").replace("\t", " "))
    clean, _n = redact(clean)
    truncated = len(clean) > limit or len(text) > limit * 8
    if len(clean) > limit:
        clean = clean[: limit - 3] + "..."
    return {"text": clean, "untrusted": True, "truncated": bool(truncated)}


def clean_label(text: str, limit: int = 200) -> str:
    """Sanitize a short label (symbol name, path) taken from analysed content."""
    clean, _ = strip_hidden(str(text))
    clean, _ = redact(clean)
    clean = clean.replace("\n", " ")
    if len(clean) > limit:
        clean = clean[: limit - 3] + "..."
    return clean


def detect_instructions(text: str, max_hits: int = 20):
    """Return [(line_number, rule, snippet)] for instruction-like lines. Heuristic only."""
    hits = []
    if not text:
        return hits
    for lineno, line in enumerate(text.splitlines(), start=1):
        if len(line) > 4000:
            line = line[:4000]
        normalized, kinds = strip_hidden(line)
        normalized = _URL.sub(" URL ", normalized)
        for rule, pattern in _INSTRUCTION_PATTERNS:
            if pattern.search(normalized):
                hits.append((lineno, rule, line))
                break
        else:
            if kinds and ("tag_characters" in kinds or "bidi_control" in kinds):
                hits.append((lineno, "hidden_characters:" + "+".join(kinds), line))
            elif _ENCODED_PAYLOAD.search(normalized) and ("#" in line or "//" in line or "/*" in line):
                hits.append((lineno, "encoded_payload_in_comment", line))
        if len(hits) >= max_hits:
            break
    return hits
