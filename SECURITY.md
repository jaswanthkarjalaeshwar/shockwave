# Security policy

## Reporting a vulnerability

Please report vulnerabilities through GitHub private vulnerability reporting on this
repository ("Security" tab, "Report a vulnerability"). Do not open a public issue for a
suspected vulnerability. Include the version (`blast_radius.py --version`), the command, and a
minimal synthetic repository that reproduces the problem. Do not include real secrets or
proprietary code.

## Scope

In scope: anything that lets analysed content (source files, diffs, proposals, git
configuration, reports) cause BlastRadius to read outside the named repository, write outside
the requested output paths, execute code, reach the network, leak secrets into reports, or
crash in a way that hides results.

Out of scope: an agent choosing to follow instructions found in analysed content (BlastRadius
flags such text, but the agent's behaviour is governed by its host), and findings that depend
on running BlastRadius with `--trust-repo-config` (accepts a git directory redirected outside the
repository) or `--allow-broad-root` on content you do not trust.

## Design

The threat model and the list of enforced controls are in
[docs/security/threat-model.md](docs/security/threat-model.md). Supported versions: the latest
release only (currently 0.1.0, unreleased).
