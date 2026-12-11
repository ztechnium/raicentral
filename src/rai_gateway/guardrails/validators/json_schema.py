"""JSON Schema subset validator for TOOL / structured payloads."""

from __future__ import annotations

from typing import Any

from rai_gateway.guardrails.domain import (
    GuardrailCategory,
    GuardrailFinding,
    GuardrailRequest,
)
from rai_gateway.mcp_security.schema_validate import validate_against_schema


class JsonSchemaValidator:
    category = GuardrailCategory.JSON_SCHEMA.value

    def validate(self, request: GuardrailRequest) -> list[GuardrailFinding]:
        schema = request.json_schema
        if not schema:
            # No schema configured → nothing to enforce for this category.
            return []

        instance = request.content
        if isinstance(instance, (str, bytes)):
            import json

            text = (
                instance.decode("utf-8", errors="replace")
                if isinstance(instance, bytes)
                else instance
            )
            try:
                instance = json.loads(text)
            except json.JSONDecodeError as exc:
                return [
                    GuardrailFinding(
                        category=self.category,
                        code="json_schema_parse_error",
                        message=f"Content is not valid JSON for schema check: {exc}",
                        severity="HIGH",
                    )
                ]

        if not isinstance(instance, (dict, list, str, int, float, bool, type(None))):
            return [
                GuardrailFinding(
                    category=self.category,
                    code="json_schema_unsupported_type",
                    message="Content type cannot be validated against JSON Schema",
                    severity="HIGH",
                )
            ]

        errors = validate_against_schema(instance, schema)
        if not errors:
            return []
        return [
            GuardrailFinding(
                category=self.category,
                code="json_schema_violation",
                message="Payload failed JSON Schema validation",
                severity="HIGH",
                metadata={"errors": errors[:20]},
            )
        ]


def extract_string_fields(value: Any, *, path: str = "$") -> list[tuple[str, str]]:
    """Walk nested dict/list and collect string leaves (for nested injection scans)."""
    out: list[tuple[str, str]] = []
    if isinstance(value, str):
        out.append((path, value))
    elif isinstance(value, dict):
        for key, child in value.items():
            out.extend(extract_string_fields(child, path=f"{path}.{key}"))
    elif isinstance(value, list):
        for idx, child in enumerate(value):
            out.extend(extract_string_fields(child, path=f"{path}[{idx}]"))
    return out
