# Language and artifact support

## Python (ast, supported)

Resolved: absolute and relative imports, `import x as y`, `from x import y as z`, star imports
(respecting `__all__`), package `__init__` re-exports, module maps for the repository root,
`src/` layouts, every directory with `pyproject.toml`/`setup.py`/`setup.cfg`, and namespace
packages, then the importing file's own folder when that folder is not a package (observed),
then a package anywhere else in the repository matched by its name (inferred, nearest one wins, and equally
near packages are reported as an uncertainty). Calls and references through import bindings, attribute chains (`pkg.mod.func`),
`self.method`, class methods. Literal `importlib.import_module`/`__import__` (inferred edges).
Top-level functions, classes, methods and module variables with line ranges and signatures;
Pydantic, dataclass, TypedDict and ORM fields; SQLAlchemy `__tablename__`, Django models;
Flask, FastAPI (with router prefixes) and Django `urls.py` routes; `os.environ`/`os.getenv`;
HTTP client calls (`requests`, `httpx`, test clients); SQL table names in string literals;
`config["a"]["b"]` and `config.get("a.b")` style lookups; pytest and unittest tests.

Recorded as uncertainty: non-literal dynamic imports, `getattr` with computed names,
`sys.modules`/`globals()` lookups, `eval`/`exec`, service-locator and DI lookups.
Files that do not parse fall back to a line-based import scan (marked in coverage).

## JavaScript and TypeScript (tokenizer, heuristic)

Resolved: ES imports/exports (named, default, namespace, side-effect, type-only), re-export
barrels (`export * from`, `export { a as b } from`), CommonJS `require`/`module.exports`/
`exports.x`, `import()` with literal specifiers (inferred), `jest.mock`/`vi.mock`. Relative
specifiers with extension and `index` probing, TS ESM `.js` to `.ts`, `tsconfig`/`jsconfig`
`baseUrl` and `paths` with `extends` chains (JSONC), npm/yarn/pnpm workspace packages (entry
from `exports`/`module`/`main`, with `dist/` mapped back to `src/`). Express-style routes,
NestJS decorators, Next.js `pages/` and `app/` routes, `fetch`/axios-style HTTP calls,
`process.env`, `import.meta.env`, Prisma client calls, SQL strings.

Not modelled: type-level dependencies beyond imports, class member granularity, decorators
other than routes, re-assignment of imported bindings, JSX semantics. Comments, strings,
templates and regex literals are skipped by the tokenizer, so text in them is never mistaken
for imports.

## Other artifacts

JSON, TOML (Python 3.11+), INI and `.env` templates (keys, not values); SQL DDL (create, alter,
drop, rename, truncate, index, view); Prisma models; `package.json`, `requirements*.txt` and
`pyproject.toml` dependencies; Dockerfile `COPY`/`ADD`/`CMD`/`ENTRYPOINT`; GitHub workflow
`run:` paths, local actions and path filters.

## Excluded with a coverage note

`node_modules`, VCS and tool caches; `vendor/`, `third_party/`; `dist/`, `build/`, `out/`,
`coverage/`; minified files; files with `@generated` or "Code generated ... DO NOT EDIT"
headers (kept as graph nodes so importers still resolve); binary files; files over the byte
cap; `.env` files and key material; symlinks; user `--exclude` globs.

## Unsupported

Other languages appear under `coverage.unsupported`. YAML configuration keys (other than
workflows and pnpm workspaces), GraphQL schemas, protobuf, and cross-repository consumers are
not analysed.
