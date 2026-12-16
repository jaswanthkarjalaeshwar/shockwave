# ADR 0002: Two-phase traversal and impact modes

Status: accepted (2026-12-16)

Context: a single BFS over all edges classifies a node by whichever path is found first, so a
node reachable through an observed import could be labelled "runtime" because an inferred
HTTP match happened to be shorter. File-level traversal also over-reports: every importer of a
module is flagged even when it imports an unchanged name.

Decision: pass 1 walks observed static edges only; pass 2 continues with inferred and runtime
edges and labels newly reached nodes potential_runtime. Nodes carry a mode (import, symbol,
whole, broken); only symbol, whole and broken spread, and named imports spread only when they
import a changed name. Module-level side-effect changes (not imports, docstrings or main
guards) spread to every importer.

Consequences: precise, explainable classes; conservative where semantics are unknown
(namespace escapes, side effects, dynamic imports). More code than a plain closure.
