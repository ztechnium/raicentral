"""Authoritative decision preservation for ACS adapters (RAI-WP16)."""

from __future__ import annotations

from rai_gateway.agent_control.domain import (
    ClientDecisionHint,
    ControlDecision,
    ControlEffect,
)


def client_hint_conflicts(
    *,
    authoritative_effect: str,
    authoritative_allowed: bool,
    hint: ClientDecisionHint | None,
) -> bool:
    """True when a client hint would change the server decision if honored."""
    if hint is None:
        return False
    if hint.preferred_effect is not None:
        preferred = str(hint.preferred_effect).upper()
        if preferred != str(authoritative_effect).upper():
            return True
    if hint.preferred_allowed is not None and bool(hint.preferred_allowed) != bool(
        authoritative_allowed
    ):
        return True
    return False


def finalize_authoritative_decision(
    *,
    allowed: bool,
    effect: str,
    reason_code: str,
    human_explanation: str,
    acs_version: str,
    operation: str,
    receipt_id=None,
    client_hint: ClientDecisionHint | None = None,
    details: dict | None = None,
) -> ControlDecision:
    """Build a ControlDecision that never adopts the client preferred effect."""
    normalized_effect = str(effect).upper()
    if normalized_effect not in {
        ControlEffect.ALLOW.value,
        ControlEffect.DENY.value,
        ControlEffect.REQUIRE_APPROVAL.value,
    }:
        # Fail closed: unknown effects become DENY.
        allowed = False
        normalized_effect = ControlEffect.DENY.value
        reason_code = "UNKNOWN_EFFECT_FAIL_CLOSED"
        human_explanation = "Unknown control effect; denied"

    # Non-ALLOW effects never execute as allowed under ACS authority rules.
    if normalized_effect != ControlEffect.ALLOW.value:
        allowed = False

    ignored = client_hint_conflicts(
        authoritative_effect=normalized_effect,
        authoritative_allowed=allowed,
        hint=client_hint,
    )
    body = dict(details or {})
    if ignored and client_hint is not None:
        body["ignored_client_hint"] = {
            "preferred_effect": client_hint.preferred_effect,
            "preferred_allowed": client_hint.preferred_allowed,
        }

    return ControlDecision(
        allowed=bool(allowed),
        effect=normalized_effect,
        reason_code=reason_code,
        human_explanation=human_explanation,
        acs_version=acs_version,
        operation=operation,
        receipt_id=receipt_id,
        client_hint_ignored=ignored,
        authoritative=True,
        details=body,
    )
