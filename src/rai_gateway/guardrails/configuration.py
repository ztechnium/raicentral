"""Read, validate and save guardrail configuration."""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.orm import Session

from rai_gateway.guardrails.engine import ActiveGuardrail, GuardrailEngine
from rai_gateway.guardrails.templates import (
    BY_KEY,
    DEFAULT_MAX_CHARS,
    ENFORCE,
    MASK,
    MASK_STYLES,
    MODES,
    OFF,
    TEMPLATES,
    GuardrailTemplate,
)
from rai_gateway.models.database import AdminAudit
from rai_gateway.models.guardrails import GuardrailConfiguration
from rai_gateway.models.registry import AISystem

MAX_TERMS = 200
MAX_TERM_LENGTH = 200
MAX_CHARS_RANGE = (100, 5_000_000)


class GuardrailConfigError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def default_settings(template: GuardrailTemplate) -> dict[str, Any]:
    return {
        "action": template.default_action,
        "surfaces": list(template.default_surfaces),
        "detectors": list(template.detectors),
        "mask_style": "LABEL",
        "terms": [],
        "allow_terms": [],
        "max_chars": DEFAULT_MAX_CHARS,
    }


def _choices(name: str, value: Any, allowed: tuple[str, ...]) -> list[str]:
    if not isinstance(value, list) or not value:
        raise GuardrailConfigError("INVALID_SETTINGS", f"Choose at least one of {name}")
    unknown = [v for v in value if v not in allowed]
    if unknown:
        raise GuardrailConfigError(
            "INVALID_SETTINGS", f"Unsupported {name}: {', '.join(map(str, unknown))}"
        )
    return [v for v in allowed if v in value]


def _terms(name: str, value: Any) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise GuardrailConfigError("INVALID_SETTINGS", f"{name} must be a list of text")
    cleaned = list(dict.fromkeys(v.strip() for v in value if v.strip()))
    if len(cleaned) > MAX_TERMS:
        raise GuardrailConfigError(
            "INVALID_SETTINGS", f"{name}: at most {MAX_TERMS} entries"
        )
    if any(not 2 <= len(v) <= MAX_TERM_LENGTH for v in cleaned):
        raise GuardrailConfigError(
            "INVALID_SETTINGS", f"{name}: use 2 to {MAX_TERM_LENGTH} characters each"
        )
    return cleaned


def validate_settings(
    template: GuardrailTemplate, mode: str, overrides: dict[str, Any]
) -> dict[str, Any]:
    if mode not in MODES:
        raise GuardrailConfigError(
            "INVALID_MODE", f"mode must be one of {', '.join(MODES)}"
        )
    merged = default_settings(template)
    merged.update({k: v for k, v in overrides.items() if v is not None})
    if merged["action"] not in template.actions:
        raise GuardrailConfigError(
            "INVALID_SETTINGS",
            f"{template.name} supports: {', '.join(template.actions)}",
        )
    merged["surfaces"] = _choices("surfaces", merged["surfaces"], template.surfaces)
    merged["detectors"] = _choices("detectors", merged["detectors"], template.detectors)
    if merged["mask_style"] not in MASK_STYLES:
        raise GuardrailConfigError("INVALID_SETTINGS", "Unsupported mask style")
    merged["terms"] = _terms("terms", merged["terms"])
    merged["allow_terms"] = _terms("allow_terms", merged["allow_terms"])
    limit = merged["max_chars"]
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not MAX_CHARS_RANGE[0] <= limit <= MAX_CHARS_RANGE[1]
    ):
        raise GuardrailConfigError(
            "INVALID_SETTINGS",
            f"max_chars must be between {MAX_CHARS_RANGE[0]} and {MAX_CHARS_RANGE[1]}",
        )
    if mode != OFF and template.requires_terms and not merged["terms"]:
        raise GuardrailConfigError(
            "TERMS_REQUIRED",
            f"Add at least one term before you turn on {template.name}",
        )
    return merged


def _activate(
    template: GuardrailTemplate, mode: str, settings: dict[str, Any]
) -> ActiveGuardrail:
    s = {**default_settings(template), **(settings or {})}
    return ActiveGuardrail(
        template=template,
        mode=mode,
        action=s["action"],
        surfaces=frozenset(s["surfaces"]),
        # A detector removed in a later release must not break a saved configuration.
        detectors=tuple(k for k in template.detectors if k in s["detectors"]),
        mask_style=s["mask_style"],
        terms=tuple(s["terms"]),
        allow_terms=tuple(s["allow_terms"]),
        max_chars=s["max_chars"],
    )


class GuardrailConfigurationService:
    def __init__(self, db: Session) -> None:
        self._db = db

    def _rows(
        self, ai_system_id: UUID | None
    ) -> tuple[dict[str, GuardrailConfiguration], dict[str, GuardrailConfiguration]]:
        scope = GuardrailConfiguration.ai_system_id.is_(None)
        if ai_system_id is not None:
            scope = or_(scope, GuardrailConfiguration.ai_system_id == ai_system_id)
        org: dict[str, GuardrailConfiguration] = {}
        system: dict[str, GuardrailConfiguration] = {}
        for row in self._db.query(GuardrailConfiguration).filter(scope).all():
            (org if row.ai_system_id is None else system)[row.template_key] = row
        return org, system

    def active(self, ai_system_id: UUID | None) -> list[ActiveGuardrail]:
        """Enabled guardrails for a system: its own row wins over the organization's."""
        from rai_gateway.core.tenant_scope import session_tenant_id
        from rai_gateway.provider_gateway.production.domain import PolicyCacheNamespace
        from rai_gateway.provider_gateway.production.policy_cache import (
            shared_policy_cache,
        )

        tid = session_tenant_id(self._db)
        cache_key = f"active:{ai_system_id}" if ai_system_id is not None else "active:__org__"
        cached = shared_policy_cache.get(
            PolicyCacheNamespace.GUARDRAIL_CONFIG, cache_key, tenant_id=tid
        )
        if cached is not None and cached.payload.get("empty"):
            return []

        org, system = self._rows(ai_system_id)
        items = [
            _activate(BY_KEY[key], row.mode, row.settings)
            for key, row in {**org, **system}.items()
            if row.mode != OFF and key in BY_KEY
        ]
        if not items:
            shared_policy_cache.put(
                PolicyCacheNamespace.GUARDRAIL_CONFIG,
                cache_key,
                {"empty": True},
                ttl_seconds=30.0,
                tenant_id=tid,
            )
        return items

    def _invalidate_cache(self, ai_system_id: UUID | None) -> None:
        from rai_gateway.core.tenant_scope import session_tenant_id
        from rai_gateway.provider_gateway.production.domain import PolicyCacheNamespace
        from rai_gateway.provider_gateway.production.policy_cache import (
            shared_policy_cache,
        )

        tid = session_tenant_id(self._db)
        if ai_system_id is None:
            shared_policy_cache.invalidate(
                PolicyCacheNamespace.GUARDRAIL_CONFIG,
                "org_guardrail_update",
                tenant_id=tid,
            )
        else:
            shared_policy_cache.invalidate_local_key(
                PolicyCacheNamespace.GUARDRAIL_CONFIG,
                f"active:{ai_system_id}",
                tenant_id=tid,
            )

    def engine(
        self, ai_system_id: UUID | None, *, can_mask: bool = True
    ) -> GuardrailEngine:
        return GuardrailEngine(self.active(ai_system_id), can_mask=can_mask)

    def _require_system(self, ai_system_id: UUID | None) -> None:
        if ai_system_id is None:
            return
        if not self._db.query(AISystem.id).filter(AISystem.id == ai_system_id).first():
            raise GuardrailConfigError("NOT_FOUND", "AI system not found", 404)

    @staticmethod
    def _template(key: str) -> GuardrailTemplate:
        template = BY_KEY.get(key)
        if template is None:
            raise GuardrailConfigError("NOT_FOUND", "Unknown guardrail template", 404)
        return template

    def catalog(self, ai_system_id: UUID | None = None) -> list[dict[str, Any]]:
        self._require_system(ai_system_id)
        org, system = self._rows(ai_system_id)
        return [
            {
                **t.to_dict(),
                "configuration": _view(t, org.get(t.key), system.get(t.key)),
            }
            for t in TEMPLATES
        ]

    def save(
        self,
        key: str,
        *,
        mode: str,
        overrides: dict[str, Any],
        ai_system_id: UUID | None,
        actor: str,
        actor_role: str,
        reason: str | None = None,
    ) -> dict[str, Any]:
        template = self._template(key)
        self._require_system(ai_system_id)
        settings = validate_settings(template, mode, overrides)
        org, system = self._rows(ai_system_id)
        row = (org if ai_system_id is None else system).get(key)
        previous = row.mode if row else None
        if row is None:
            row = GuardrailConfiguration(
                template_key=key, ai_system_id=ai_system_id, revision=0
            )
            self._db.add(row)
        row.mode = mode
        row.settings = settings
        row.revision = int(row.revision or 0) + 1
        row.updated_by = actor
        (org if ai_system_id is None else system)[key] = row
        self._audit(
            "guardrail.configured", key, ai_system_id, actor, actor_role, reason,
            previous_mode=previous or OFF,
            mode=mode,
            revision=row.revision,
            settings={
                k: v for k, v in settings.items() if k not in ("terms", "allow_terms")
            },
            term_count=len(settings["terms"]),
            allow_term_count=len(settings["allow_terms"]),
        )  # fmt: skip
        self._db.commit()
        self._invalidate_cache(ai_system_id)
        return {
            **template.to_dict(),
            "configuration": _view(template, org.get(key), system.get(key)),
        }

    def reset(
        self,
        key: str,
        *,
        ai_system_id: UUID | None,
        actor: str,
        actor_role: str,
    ) -> dict[str, Any]:
        """Remove a saved row: the system inherits again, the organization is OFF."""
        template = self._template(key)
        self._require_system(ai_system_id)
        org, system = self._rows(ai_system_id)
        row = (org if ai_system_id is None else system).pop(key, None)
        if row is not None:
            self._audit(
                "guardrail.reset", key, ai_system_id, actor, actor_role, None,
                previous_mode=row.mode,
            )  # fmt: skip
            self._db.delete(row)
            self._db.commit()
            self._invalidate_cache(ai_system_id)
        return {
            **template.to_dict(),
            "configuration": _view(template, org.get(key), system.get(key)),
        }

    def preview(
        self,
        text: str,
        surface: str,
        *,
        ai_system_id: UUID | None,
        template_key: str | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Dry run. With a template it runs as ENFORCE even when it is off."""
        self._require_system(ai_system_id)
        if template_key:
            template = self._template(template_key)
            settings = validate_settings(template, OFF, overrides or {})
            active = [_activate(template, ENFORCE, settings)]
        else:
            active = self.active(ai_system_id)
        engine = GuardrailEngine(active, can_mask=surface != "TOOL_CALL")
        masked = engine.text(text, surface)
        outcome = engine.outcome
        return {
            **outcome.to_dict(),
            "evaluated": len(active),
            "output": masked if outcome.decision == MASK else None,
        }

    def _audit(
        self,
        action: str,
        key: str,
        ai_system_id: UUID | None,
        actor: str,
        actor_role: str,
        reason: str | None,
        **details: Any,
    ) -> None:
        self._db.add(
            AdminAudit(
                trace_id=uuid.uuid4().hex,
                actor_user_id=actor,
                actor_role=actor_role,
                action=action,
                target={
                    "template_key": key,
                    "ai_system_id": str(ai_system_id) if ai_system_id else None,
                    **details,
                },
                reason=reason,
            )
        )


def _view(
    template: GuardrailTemplate,
    org: GuardrailConfiguration | None,
    system: GuardrailConfiguration | None,
) -> dict[str, Any]:
    row = system or org
    source = "AI_SYSTEM" if system else "ORGANIZATION" if org else "DEFAULT"
    return {
        "mode": row.mode if row else OFF,
        "source": source,
        **default_settings(template),
        **((row.settings or {}) if row else {}),
        "revision": row.revision if row else 0,
        "updated_by": row.updated_by if row else None,
        "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
    }
