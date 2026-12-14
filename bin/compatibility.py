"""Compare the current OpenAPI contracts with an earlier Git revision."""
import argparse
import json
import subprocess
from urllib.parse import unquote

import yaml

from contracts import METHODS, ROOT, UniqueLoader, check_refs


def load(content):
    spec = yaml.load(content, Loader=UniqueLoader)
    check_refs(spec, spec)
    return spec


def resolve(node, document):
    if "$ref" not in node:
        return node
    target = document
    for part in unquote(node["$ref"][2:]).split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        target = target[int(key)] if isinstance(target, list) else target[key]
    return {**target, **{k: v for k, v in node.items() if k != "$ref"}}


def compare(old, new):
    results = []

    def record(level, location, change):
        results.append(dict(level=level, location=location, change=change))

    def schema(a, b, where, request, seen=frozenset()):
        if not isinstance(a, dict) or not isinstance(b, dict):
            if a != b:
                record("review", where, "boolean schema changed")
            return
        pair = (a.get("$ref"), b.get("$ref"))
        if any(pair):
            if pair in seen:
                return
            seen = seen | {pair}
            a, b = resolve(a, old), resolve(b, new)
        for key in ("type", "format"):
            if a.get(key) != b.get(key):
                record("breaking" if key == "type" else "review", where, f"{key} changed")
        for key in ("items", "additionalProperties"):
            if key in a or key in b:
                schema(a.get(key, {}), b.get(key, {}), f"{where}/{key}", request, seen)
        for key in ("allOf", "oneOf", "anyOf"):
            left, right = a.get(key, []), b.get(key, [])
            if len(left) != len(right):
                record("review", where, f"{key} alternatives changed")
            for i, (aa, bb) in enumerate(zip(left, right)):
                schema(aa, bb, f"{where}/{key}/{i}", request, seen)
        left, right = a.get("properties", {}), b.get("properties", {})
        before, after = set(a.get("required", [])), set(b.get("required", []))
        for key in sorted((after - before) if request else (before - after)):
            record("breaking", f"{where}/{key}", "new required input" if request else "response no longer required")
        for key in sorted(left.keys() - right.keys()):
            record("breaking", f"{where}/{key}", "property removed")
        for key in sorted(right.keys() - left.keys()):
            if not request or key not in after:
                record("addition", f"{where}/{key}", "property added")
        for key in sorted(left.keys() & right.keys()):
            schema(left[key], right[key], f"{where}/{key}", request, seen)
        handled = {"description", "example", "examples", "title", "properties", "required",
                   "type", "format", "items", "additionalProperties", "allOf", "oneOf", "anyOf"}
        for key in sorted((a.keys() | b.keys()) - handled):
            if a.get(key) != b.get(key):
                record("review", where, f"{key} changed")

    def operations(spec):
        return {f"{method.upper()} {path}": (item, op)
                for path, item in spec["paths"].items()
                for method, op in item.items() if method in METHODS}

    def parameters(spec, item, op):
        values = [resolve(p, spec) for p in item.get("parameters", []) + op.get("parameters", [])]
        return {(p["in"], p["name"]): p for p in values}

    def content(a, b, path, request):
        a, b = resolve(a, old), resolve(b, new)
        if request and b.get("required") and not a.get("required"):
            record("breaking", path, "request body now required")
        for media, description in a.get("content", {}).items():
            if media not in b.get("content", {}):
                record("breaking", path, f"{media} removed")
            else:
                schema(description.get("schema", {}), b["content"][media].get("schema", {}),
                       f"{path}/{media}", request)

    previous, current = operations(old), operations(new)
    for path in sorted(current.keys() - previous.keys()):
        record("addition", path, "operation added")
    for path in sorted(previous.keys() - current.keys()):
        record("breaking", path, "operation removed")
    for path in sorted(previous.keys() & current.keys()):
        old_item, a = previous[path]
        new_item, b = current[path]
        if a["operationId"] != b["operationId"]:
            record("breaking", path, "operationId changed")
        if a.get("security", old.get("security")) != b.get("security", new.get("security")):
            record("review", path, "security changed")
        left, right = parameters(old, old_item, a), parameters(new, new_item, b)
        for key in sorted(left.keys() | right.keys()):
            location = f"{path}/{key[0]}/{key[1]}"
            if key not in right:
                record("breaking", location, "parameter removed")
            elif right[key].get("required") and not left.get(key, {}).get("required"):
                record("breaking", location, "new required parameter")
            elif key not in left:
                record("addition", location, "optional parameter added")
            else:
                schema(left[key].get("schema", {}), right[key].get("schema", {}), location, True)
        content(a.get("requestBody", {}), b.get("requestBody", {}), path + "/body", True)
        for status, response in a["responses"].items():
            if status not in b["responses"]:
                record("breaking", path, f"response {status} removed")
            else:
                content(response, b["responses"][status], f"{path}/{status}", False)
    return results


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT).decode().strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    revision = git("rev-parse", "--verify", "--end-of-options", parser.parse_args().base + "^{commit}")
    previous = {name for name in git("ls-tree", "--name-only", revision).splitlines() if name.endswith(".yaml")}
    if not previous:
        raise ValueError("Baseline contains no contracts")
    current = {p.name for p in ROOT.glob("*.yaml")}
    findings = {}
    for name in sorted(previous | current):
        old = load(git("show", f"{revision}:{name}")) if name in previous else {"paths": {}}
        new = load((ROOT / name).read_bytes()) if name in current else {"paths": {}}
        findings[name] = compare(old, new)
    print(json.dumps({"base": revision, "findings": findings}, ensure_ascii=False, indent=2))
    return 1 if any(f["level"] != "addition" for group in findings.values() for f in group) else 0


if __name__ == "__main__":
    raise SystemExit(main())
