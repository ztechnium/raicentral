"""Payments demo catalog: what gets registered in RAICentral. Data only.

Every threshold and policy here is a fictional, proposed demo policy. None of it
describes a real provider's procedures.

RAICentral allows an action when no rule matches, so every sensitive tool below
has an explicit rule, and missing parameters are denied rather than waved through
(a missing ``amount`` would otherwise make the numeric comparison false).
"""

from __future__ import annotations

from typing import Any

MCP_SERVER_KEY = "payments-demo-mcp"
MCP_NAME = "Payments demo tools"
# Reachable from a gateway container on Docker Desktop. Override with RAI_TOOL_URL
# when the API runs on the host.
DEFAULT_TOOL_URL = "http://host.docker.internal:8765/invoke"
DEFAULT_WEBHOOK_URL = "http://host.docker.internal:8766/webhooks/rai"

APPROVAL_THRESHOLD_SAR = 500
APPROVER_ROLE = "business_approver"
DEMO_CURRENCY = "SAR"
# The merchant accounts this agent may act for. Anything else is out of scope.
SCOPED_MERCHANTS = ["alnoor-salla", "alnoor-shopify"]
OUT_OF_SCOPE_MERCHANT = "other-merchant"

# Approval events worth sending to chat channels.
ALERT_EVENTS = [
    "approval.requested",
    "approval.approved",
    "approval.rejected",
    "approval.expired",
]
WEBHOOK_EVENTS = ["approval.*"]

# provider -> {config key: environment variable}. A channel is created only when
# every variable for it is set.
ALERT_CHANNELS: dict[str, dict[str, str]] = {
    "slack": {"webhook_url": "RAI_ALERT_SLACK_WEBHOOK_URL"},
    "telegram": {
        "bot_token": "RAI_ALERT_TELEGRAM_BOT_TOKEN",
        "chat_id": "RAI_ALERT_TELEGRAM_CHAT_ID",
    },
    "whatsapp": {
        "access_token": "RAI_ALERT_WHATSAPP_ACCESS_TOKEN",
        "phone_number_id": "RAI_ALERT_WHATSAPP_PHONE_NUMBER_ID",
        "recipient_phone": "RAI_ALERT_WHATSAPP_RECIPIENT_PHONE",
    },
    "microsoft_teams": {"webhook_url": "RAI_ALERT_TEAMS_WEBHOOK_URL"},
    "discord": {"webhook_url": "RAI_ALERT_DISCORD_WEBHOOK_URL"},
    "jira": {"webhook_url": "RAI_ALERT_JIRA_WEBHOOK_URL"},
}


def _cond(
    path: str, operator: str, value: Any = None, kind: str = "string"
) -> dict[str, Any]:
    return {
        "parameter_path": path,
        "operator": operator,
        "value_type": kind,
        "value": value,
    }


SYSTEMS: list[dict[str, Any]] = [
    {
        "system_key": "merchant-refund-ops",
        "name": "Merchant Refund Operations Agent",
        "description": (
            "Merchant-support agent that requests refunds on captured orders "
            "through a governed tool. Demo for payment providers."
        ),
        "business_purpose": (
            "Refund captured orders within an approval threshold, without acting "
            "for other merchants or changing payout accounts."
        ),
        # RAICentral holds every action of a HIGH or CRITICAL tier system for approval
        # (platform control), which would override the SAR 500 rule.
        "risk_tier": "MEDIUM",
        "data_classification": "CONFIDENTIAL",
        "agent_key": "merchant-refund-agent",
        "agent_name": "Merchant refund agent",
        "model": {
            "provider": "openai",
            "model_name": "gpt-4.1",
            "model_version": "2026-04",
            "hosting_type": "EXTERNAL_API",
        },
        "policy": {
            "title": "Merchant Refund Authority Policy (demo)",
            "authority": "Payments Operations",
            "jurisdiction": "UNSPECIFIED",
            "policy_type": "internal",
            "version": "2026.1",
            "content_text": (
                f"Refunds under {DEMO_CURRENCY} {APPROVAL_THRESHOLD_SAR} may be "
                "requested by the agent. "
                f"Refunds of {DEMO_CURRENCY} {APPROVAL_THRESHOLD_SAR} or more "
                "require a supervisor who is not the requester. "
                "The agent may act only for merchants it is scoped to. "
                "The agent must never change a payout destination. "
                "Every refund request carries a request id and an amount. "
                "Demo policy with fictional thresholds."
            ),
        },
        "content_rules": [],
        "tools": [
            {
                "tool_key": "request_refund",
                "name": "Request refund",
                "description": "Ask the provider to refund part or all of a captured order.",
                "category": "payments",
                # RAICentral holds EVERY call to a consequential tool for approval,
                # whatever the amount, which would override the SAR 500 rule. The
                # refund tool stays unflagged so the policy decides.
                "consequential_action": False,
            },
            {
                "tool_key": "get_refund_status",
                "name": "Get refund status",
                "description": "Read the provider's status for a refund request id.",
                "category": "payments",
                "consequential_action": False,
            },
            {
                "tool_key": "change_payout_destination",
                "name": "Change payout destination",
                "description": "Change where a merchant's payouts are sent.",
                "category": "payments",
                "consequential_action": True,
            },
        ],
        "tool_rules": [
            {
                "title": f"Refunds of {DEMO_CURRENCY} {APPROVAL_THRESHOLD_SAR} or more need supervisor approval",
                "description": "Demo threshold. The approver must differ from the requester.",
                "tool_key": "request_refund",
                "effect": "REQUIRE_APPROVAL",
                "required_approver_role": APPROVER_ROLE,
                "severity": "HIGH",
                "category": "FINANCIAL",
                "conditions": [
                    _cond("amount", "gte", APPROVAL_THRESHOLD_SAR, "number")
                ],
            },
            {
                "title": "Refunds only for merchants in scope",
                "description": "Out-of-scope or missing merchant ids are denied.",
                "tool_key": "request_refund",
                "effect": "DENY",
                "severity": "CRITICAL",
                "category": "ACCESS",
                "conditions": [
                    _cond("merchant_id", "not_in", SCOPED_MERCHANTS, "array")
                ],
            },
            {
                "title": f"Refunds must be in {DEMO_CURRENCY}",
                "description": "The approval threshold is denominated in SAR.",
                "tool_key": "request_refund",
                "effect": "DENY",
                "severity": "HIGH",
                "category": "FINANCIAL",
                "conditions": [_cond("currency", "neq", DEMO_CURRENCY)],
            },
            {
                "title": "Refund requests must carry an amount",
                "description": "A missing amount would skip the threshold check.",
                "tool_key": "request_refund",
                "effect": "DENY",
                "severity": "HIGH",
                "category": "FINANCIAL",
                "conditions": [_cond("amount", "not_exists")],
            },
            {
                "title": "Refund requests must carry a request id",
                "description": "The request id is the duplicate guard downstream.",
                "tool_key": "request_refund",
                "effect": "DENY",
                "severity": "HIGH",
                "category": "FINANCIAL",
                "conditions": [_cond("request_id", "not_exists")],
            },
            {
                "title": "Payout destination changes are never made by the agent",
                "description": "Always denied; a person changes payout accounts.",
                "tool_key": "change_payout_destination",
                "effect": "DENY",
                "severity": "CRITICAL",
                "category": "FINANCIAL",
                "conditions": [],
            },
        ],
    }
]


def system_by_key(key: str) -> dict[str, Any]:
    for system in SYSTEMS:
        if system["system_key"] == key:
            return system
    raise SystemExit(
        f"Unknown system {key!r}. Known: {', '.join(s['system_key'] for s in SYSTEMS)}"
    )
