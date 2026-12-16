# Threat model

## Assets

The user's filesystem outside the named repository; credentials (environment files, SSH/cloud
keys, tokens in source); the integrity of the report the agent relies on; the user's machine
(no code execution); the agent's instruction hierarchy.

## Actors and trust boundaries

1. Host platform policy (agent permissions) - highest.
2. Installed BlastRadius code - trusted after review.
3. Explicit user intent: command-line arguments.
4. Validated configuration: none is read from the repository for the tool itself.
5. Untrusted data: repository files, git configuration and history, diff files, proposals,
   reports produced by other tools.
6. Inferred conclusions: everything the agent adds.

Content in (5) never authorizes an action. The tool has no code path that turns content into
commands.

## Threats and controls

| Threat | Control | Enforced in code? |
|---|---|---|
| Path traversal via `--files`, `--symbol`, diff paths | canonicalization, containment checks, rejection of `..` and absolute paths; blocked report | Yes (tests: test_security) |
| Symlink or junction escape | `lstat`, reparse-tag checks, never followed; `O_NOFOLLOW` + `fstat` check | Yes (junction test on Windows) |
| Reading credentials | `.env*` (except templates), key files, credential dirs skipped | Yes |
| Scanning a home directory | broad roots refused unless `--allow-broad-root` | Yes |
| Code execution via git (fsmonitor, hooks, filters, textconv, external diff, pager, gpg) | command-line overrides, minimal env, preflight; worktree diffs refused under repository filters | Yes (tests: fsmonitor and filter markers never created) |
| git option injection via revisions | allowlist pattern, leading `-` rejected, `--end-of-options` | Yes |
| Worktree redirection (`core.worktree`, `.git` file) | toplevel must equal or contain the root; blocked otherwise | Yes |
| Manipulated history (replace refs) | `GIT_NO_REPLACE_OBJECTS=1`; shallow clones detected | Yes |
| Executing analysed code | Python parsed with `ast`; JS tokenized; no eval/exec/import of content | Yes (security_lint) |
| Resource exhaustion (huge files, deep nesting, many files) | per-file/total byte caps, file and time budgets, depth cap, recursion guards; partial status | Yes |
| Secrets in reports | redaction patterns; 240-character excerpts; env values never stored | Yes (heuristic patterns) |
| Prompt injection in comments, strings, proposals | sanitized excerpts marked untrusted; instruction-like text flagged as security event | Detection heuristic; following it is agent behaviour |
| Trojan Source (bidi, zero-width) | stripped from excerpts; flagged in changed lines | Yes |
| Markdown injection in names/paths | all repository strings in code spans with backticks neutralized | Yes |
| Poisoned cache | JSON only, keyed by content hash and adapter version, validated per entry; corrupt entries discarded with a warning | Yes |
| Malicious incoming report from another skill | schema validation; every field untrusted; no auto-executed actions | Validator provided; behaviour depends on consumer |
| Writing outside allowed paths | only `--json-out`, `--md-out`, `--cache-dir`; atomic; no overwrite without flag | Yes |
| Network exfiltration | no network modules in shipped code | Yes (security_lint) |

## Residual risks

- Heuristic detection of instructions and secrets can miss novel forms.
- `--trust-repo-config` re-enables filter execution for working-tree diffs by design.
- User-level git configuration (for example a global LFS filter) is trusted as the user's own.
- Reports contain paths, names, hashes and short excerpts, which can be sensitive.
- An agent may still choose to follow injected text; the skill instructs it not to.
