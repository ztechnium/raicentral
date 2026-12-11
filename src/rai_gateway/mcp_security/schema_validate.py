"""Lightweight JSON Schema subset validator (no external jsonschema dep)."""

from __future__ import annotations

from typing import Any


def _type_ok(value: Any, expected: str) -> bool:
    mapping: dict[str, type | tuple[type, ...]] = {
        "object": dict,
        "array": list,
        "string": str,
        "integer": int,
        "number": (int, float),
        "boolean": bool,
        "null": type(None),
    }
    py = mapping.get(expected)
    if py is None:
        return True
    if expected == "number" and isinstance(value, bool):
        return False
    if expected == "integer" and isinstance(value, bool):
        return False
    return isinstance(value, py)


def validate_against_schema(
    instance: Any, schema: dict[str, Any] | None
) -> list[str]:
    """Return a list of validation error messages (empty if ok)."""
    if not schema:
        return []
    errors: list[str] = []
    _validate(instance, schema, path="$", errors=errors)
    return errors


def _validate(
    instance: Any,
    schema: dict[str, Any],
    *,
    path: str,
    errors: list[str],
) -> None:
    expected_type = schema.get("type")
    if isinstance(expected_type, str):
        if not _type_ok(instance, expected_type):
            errors.append(f"{path}: expected type {expected_type}")
            return
    elif isinstance(expected_type, list):
        if not any(
            isinstance(t, str) and _type_ok(instance, t) for t in expected_type
        ):
            errors.append(f"{path}: expected one of types {expected_type}")
            return

    enum_values = schema.get("enum")
    if isinstance(enum_values, list) and instance not in enum_values:
        errors.append(f"{path}: value not in enum")

    if isinstance(instance, dict):
        props = schema.get("properties")
        if isinstance(props, dict):
            for key, subschema in props.items():
                if key in instance and isinstance(subschema, dict):
                    _validate(
                        instance[key],
                        subschema,
                        path=f"{path}.{key}",
                        errors=errors,
                    )
        required = schema.get("required")
        if isinstance(required, list):
            for key in required:
                if key not in instance:
                    errors.append(f"{path}: missing required property '{key}'")
        additional = schema.get("additionalProperties", True)
        if additional is False and isinstance(props, dict):
            for key in instance:
                if key not in props:
                    errors.append(f"{path}: unexpected property '{key}'")

    if isinstance(instance, list):
        items = schema.get("items")
        if isinstance(items, dict):
            for idx, item in enumerate(instance):
                _validate(item, items, path=f"{path}[{idx}]", errors=errors)
