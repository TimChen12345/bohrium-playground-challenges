#!/usr/bin/env python3
"""Discover actual case inputs, and check proposed results before publishing."""
import argparse
import json
from pathlib import Path
import sys

from sciparse import write_json


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)


def discover(root, case):
    root = root.resolve()
    pdfs = sorted({p.resolve() for p in root.rglob("*")
                   if p.suffix.lower() == ".pdf" and p.is_file() and p.resolve().is_relative_to(root)})
    named = set()
    for value in strings({k: v for k, v in case.items() if k != "output_contract"}):
        if value.lower().endswith(".pdf") and "\n" not in value and len(value) < 512:
            path = (root / value).resolve()
            if path in pdfs:
                named.add(path)
    return {"task_path": str(root / "task.md") if (root / "task.md").is_file() else None,
            "case_id": case.get("case_id"), "output_contract": case.get("output_contract"),
            "explicit_pdfs": [str(p) for p in sorted(named)], "available_pdfs": [str(p) for p in pdfs]}


def fields(contract):
    """Recognize common contract shapes; semantic constraints remain Agent work."""
    if isinstance(contract, list):
        return [f if isinstance(f, str) else f.get("name", f.get("field"))
                for f in contract if isinstance(f, (str, dict))]
    if not isinstance(contract, dict):
        return []
    if isinstance(contract.get("properties"), dict):
        return contract.get("required", [])
    for key in ("fields", "required_fields"):
        if isinstance(contract.get(key), (list, dict)):
            return fields(contract[key])
    reserved = {"type", "required", "additionalProperties", "description", "$schema", "title"}
    if set(contract) & reserved:
        return contract.get("required", []) if isinstance(contract.get("required"), list) else []
    return list(contract)


def check_schema(value, schema, path):
    """Check common JSON Schema primitives without a runtime package."""
    if not isinstance(schema, dict):
        return []
    types = {"object": dict, "array": list, "string": str, "integer": int,
             "number": (int, float), "boolean": bool, "null": type(None)}
    requested = schema.get("type", [])
    requested = [requested] if isinstance(requested, str) else requested
    known = [kind for kind in requested if kind in types] if isinstance(requested, list) else []
    if known and not any(isinstance(value, types[kind]) and
                         not (type(value) is bool and kind in ("integer", "number")) for kind in known):
        return [f"{path} must be one of: {', '.join(known)}"]
    allowed = schema.get("enum")
    errors = [f"{path} is outside the allowed enum"] if isinstance(allowed, list) and value not in allowed else []
    for key, predicate in (("minLength", lambda n: isinstance(value, str) and len(value)<n),
                           ("maxLength", lambda n: isinstance(value, str) and len(value)>n),
                           ("minItems", lambda n: isinstance(value, list) and len(value)<n),
                           ("maxItems", lambda n: isinstance(value, list) and len(value)>n),
                           ("minimum", lambda n: type(value) in (int,float) and value<n),
                           ("maximum", lambda n: type(value) in (int,float) and value>n)):
        if key in schema and predicate(schema[key]):
            errors.append(f"{path} violates {key}")
    if "const" in schema and schema["const"] != value:
        errors.append(f"{path} differs from const")
    if isinstance(value, dict):
        properties = schema.get("properties")
        if isinstance(properties, dict):
            if schema.get("additionalProperties") is False:
                errors.extend(f"Unexpected property: {path}.{key}" for key in value if key not in properties)
            for key, item in value.items():
                errors.extend(check_schema(item, properties.get(key), f"{path}.{key}"))
        required = schema.get("required")
        if isinstance(required, list):
            errors.extend(f"Missing required property: {path}.{key}" for key in required if key not in value)
    if isinstance(value, list):
        errors.extend(err for i, item in enumerate(value)
                      for err in check_schema(item, schema.get("items"), f"{path}[{i}]"))
    return errors


def advanced_schema(schema):
    if isinstance(schema, bool):
        return True
    if not isinstance(schema, dict):
        return False
    known = {"type","enum","const","required","properties","items","minLength","maxLength",
             "minItems","maxItems","minimum","maximum","additionalProperties","description",
             "title","default","examples","$schema","$comment"}
    return (bool(set(schema)-known) or isinstance(schema.get("additionalProperties"),dict)
            or any(advanced_schema(v) for v in schema.get("properties",{}).values())
            or ("items" in schema and advanced_schema(schema["items"])))


def check(case, result):
    if not isinstance(result, dict):
        return ["Result must be an object"]
    errors = []
    if "case_id" not in case or "case_id" not in result or result["case_id"] != case["case_id"]:
        errors.append("case_id must match the supplied case.json")
    contract = case.get("output_contract")
    for field in fields(contract):
        if isinstance(field, str) and field not in result:
            errors.append(f"Missing contract field: {field}")
    if isinstance(contract, dict) and any(k in contract for k in ("properties","$schema","required","oneOf","$ref","allOf","anyOf")):
        try:
            from jsonschema.validators import validator_for
            from referencing import Registry
        except ImportError:
            errors.extend(check_schema(result, contract, "$"))
            if advanced_schema(contract):
                errors.append("Install jsonschema to validate advanced contract constraints")
        else:
            try:
                validator = validator_for(contract)
                validator.check_schema(contract)
                # Empty registry disables remote schema fetching; local definitions still resolve.
                errors.extend(f"{e.json_path}: {e.message}" for e in
                              validator(contract, registry=Registry()).iter_errors(result))
            except Exception as exc:
                errors.append(f"Could not validate supplied contract: {exc}")
    elif isinstance(contract, dict) and isinstance(contract.get("fields"), list):
        for field in contract["fields"]:
            if isinstance(field, dict):
                key = field.get("name",field.get("field"))
                if key in result:
                    errors.extend(check_schema(result[key],field,f"$.{key}"))
    return errors


def no_nonfinite(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=no_nonfinite)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("/input"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inspect")
    publish = commands.add_parser("publish")
    publish.add_argument("draft", type=Path)
    publish.add_argument("--output", type=Path, default=Path("/app/output/result.json"))
    args = parser.parse_args()
    try:
        case = load(args.input / "case.json")
        if not isinstance(case, dict):
            raise ValueError("case.json must contain an object")
        if args.command == "inspect":
            print(json.dumps(discover(args.input, case), ensure_ascii=False, indent=2))
            return 0
        result = load(args.draft)
        errors = check(case, result)
        if errors:
            raise ValueError("\n".join(errors))
        write_json(args.output, result)
        return 0
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
