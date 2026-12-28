"""Frozen runtime connection and verification contracts (Step 07)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RUNTIME_CONTRACT_VERSION = "onboarding-runtime-v2"
VERIFICATION_CONTRACT_VERSION = "onboarding-verify-v2"

DELEGATION_MODES = frozenset({"NONE", "EXPLICIT", "TENANT"})

MAX_CONTROLS = 100

VERIFICATION_LIMITS = {
    "max_scenarios": MAX_CONTROLS + 1,  # every control, plus the connection
    "max_payload_bytes": 256 * 1024,
}


class RuntimeControlSelection(BaseModel):
    content_rule_ids: list[str] = Field(default_factory=list)
    tool_rule_ids: list[str] = Field(default_factory=list)
    budget_ids: list[str] = Field(default_factory=list)


class RuntimeSelectedIds(BaseModel):
    application_id: str
    ai_system_id: str | None = None
    agent_id: str | None = None
    agent_version_id: str | None = None
    runtime_identity_id: str | None = None
    controls: RuntimeControlSelection = Field(default_factory=RuntimeControlSelection)


class SaveRuntimeContextBody(BaseModel):
    expected_row_version: int = Field(ge=1)
    delegation_mode: Literal["NONE", "EXPLICIT", "TENANT"] = "NONE"
    selected: RuntimeSelectedIds


class PrepareActivationPlanBody(BaseModel):
    expected_row_version: int = Field(ge=1)
    expected_selection_digest: str


class ActivateControlsBody(BaseModel):
    expected_row_version: int = Field(ge=1)
    plan_id: str
    expected_payload_digest: str


class PrepareVerificationPlanBody(BaseModel):
    # The server decides what is checked. Refuse a caller's list instead of ignoring it.
    model_config = ConfigDict(extra="forbid")

    activation_plan_id: str
    expected_row_version: int = Field(ge=1)


class VerifyRuntimeBody(BaseModel):
    expected_row_version: int = Field(ge=1)
    plan_id: str
    expected_payload_digest: str


def default_verification_scenarios(
    targets: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """One scenario per activated control, plus the runtime connection."""
    return [
        {
            "key": "connection_preflight",
            "kind": "CONNECTIVITY",
            "description": "Selected agent and runtime identity are ready to connect",
        },
        *(
            {
                "key": f"{target['kind']}_{target['id']}",
                "kind": target["kind"].upper(),
                "target": {k: target[k] for k in ("kind", "id", "digest")},
                "description": target["title"],
            }
            for target in targets
        ),
    ]
