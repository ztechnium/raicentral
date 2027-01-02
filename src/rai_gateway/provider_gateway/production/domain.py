"""Shared types for gateway production hardening."""

from __future__ import annotations

from enum import StrEnum


class PolicyCacheNamespace(StrEnum):
    RUNTIME_IDENTITY = "runtime_identity"
    AUTHORITY_SNAPSHOT = "authority_snapshot"
    DELEGATION = "delegation"
    MODEL_PERMISSIONS = "model_permissions"
    PROVIDER_PERMISSIONS = "provider_permissions"
    BUDGET_STATE = "budget_state"
    POLICY_BUNDLE = "policy_bundle"
    MODEL_CATALOG = "model_catalog"
    ROUTE_PROFILE = "route_profile"
    GUARDRAIL_CONFIG = "guardrail_config"
    CONTENT_CONFIG = "content_config"
    VERSION_RESOURCES = "version_resources"
    PRICING_CATALOG = "pricing_catalog"
    BUDGET_RULES = "budget_rules"
    RISK_OVERLAY = "risk_overlay"
    SEARCH_INTEGRATION = "search_integration"
