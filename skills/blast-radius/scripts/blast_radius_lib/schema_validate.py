"""Minimal JSON Schema (2020-12 subset) validator, standard library only.

Supports: type, const, enum, required, properties, additionalProperties, items, minItems,
pattern, minLength, maxLength, minimum, maximum, anyOf, and local $ref (#/$defs/...).
Use it to validate BlastRadius reports (and, as a consumer, reports you did not produce):

    python -I scripts/blast_radius_lib/schema_validate.py assets/schemas/report.schema.json report.json
"""

from __future__ import annotations

import json
import re
import sys

_TYPES = {
    "object": dict, "array": list, "string": str, "boolean": bool, "null": type(None),
}


def _is_type(value, name):
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    py = _TYPES.get(name)
    return py is not None and isinstance(value, py)


def validate(instance, schema, root=None, path="$", errors=None, depth=0):
    if errors is None:
        errors = []
    root = root if root is not None else schema
    if depth > 64 or len(errors) > 200:
        return errors
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            errors.append("%s: unsupported $ref %s" % (path, ref))
            return errors
        target = root
        for part in ref[2:].split("/"):
            target = target[part]
        return validate(instance, target, root, path, errors, depth + 1)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is_type(instance, t) for t in types):
            errors.append("%s: expected %s, got %s" % (path, "/".join(types), type(instance).__name__))
            return errors
    if "const" in schema and instance != schema["const"]:
        errors.append("%s: expected constant %r" % (path, schema["const"]))
    if "enum" in schema and instance not in schema["enum"]:
        errors.append("%s: %r not in %r" % (path, instance, schema["enum"]))
    if "anyOf" in schema:
        if not any(not validate(instance, sub, root, path, [], depth + 1) for sub in schema["anyOf"]):
            errors.append("%s: no anyOf alternative matched" % path)
    if isinstance(instance, str):
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append("%s: %r does not match %s" % (path, instance[:80], schema["pattern"]))
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append("%s: longer than %d" % (path, schema["maxLength"]))
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append("%s: shorter than %d" % (path, schema["minLength"]))
    if _is_type(instance, "number"):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append("%s: below minimum %s" % (path, schema["minimum"]))
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append("%s: above maximum %s" % (path, schema["maximum"]))
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append("%s: missing required key %r" % (path, key))
        props = schema.get("properties", {})
        for key, value in instance.items():
            if key in props:
                validate(value, props[key], root, "%s.%s" % (path, key), errors, depth + 1)
            elif schema.get("additionalProperties") is False:
                errors.append("%s: unexpected key %r" % (path, key))
            elif isinstance(schema.get("additionalProperties"), dict):
                validate(value, schema["additionalProperties"], root, "%s.%s" % (path, key), errors, depth + 1)
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append("%s: fewer than %d items" % (path, schema["minItems"]))
        if "items" in schema:
            for i, item in enumerate(instance):
                validate(item, schema["items"], root, "%s[%d]" % (path, i), errors, depth + 1)
    return errors


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        sys.stderr.write("usage: schema_validate.py SCHEMA.json INSTANCE.json\n")
        return 2
    with open(argv[0], "r", encoding="utf-8") as fh:
        schema = json.load(fh)
    with open(argv[1], "r", encoding="utf-8") as fh:
        instance = json.load(fh)
    errors = validate(instance, schema)
    for e in errors:
        sys.stdout.write(e + "\n")
    sys.stdout.write("valid\n" if not errors else "%d error(s)\n" % len(errors))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
