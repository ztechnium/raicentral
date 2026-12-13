"""Native framework integrations over ACS (RAI-WP26)."""

from rai_gateway.framework_integrations.base import (
    FrameworkIntegration,
    StaticToolAuthorizer,
    ToolAuthorization,
    ToolAuthorizer,
)
from rai_gateway.framework_integrations.bypass import BypassAttemptError, BypassGuard
from rai_gateway.framework_integrations.contracts import (
    ScriptedControlEvaluator,
    run_all_framework_contracts,
    run_no_bypass_contracts_for_framework,
)
from rai_gateway.framework_integrations.crewai import CrewAIIntegration
from rai_gateway.framework_integrations.domain import (
    FrameworkCapability,
    FrameworkId,
    FrameworkIntegrationDecision,
    NativeEventKind,
    NativeFrameworkEvent,
)
from rai_gateway.framework_integrations.google_adk import GoogleAdkIntegration
from rai_gateway.framework_integrations.langgraph import LangGraphIntegration
from rai_gateway.framework_integrations.microsoft_agent import MicrosoftAgentIntegration
from rai_gateway.framework_integrations.openai_agents import OpenAIAgentsIntegration
from rai_gateway.framework_integrations.registry import (
    create_framework_integration,
    list_framework_capabilities,
    supported_framework_ids,
)

__all__ = [
    "BypassAttemptError",
    "BypassGuard",
    "CrewAIIntegration",
    "FrameworkCapability",
    "FrameworkId",
    "FrameworkIntegration",
    "FrameworkIntegrationDecision",
    "GoogleAdkIntegration",
    "LangGraphIntegration",
    "MicrosoftAgentIntegration",
    "NativeEventKind",
    "NativeFrameworkEvent",
    "OpenAIAgentsIntegration",
    "ScriptedControlEvaluator",
    "StaticToolAuthorizer",
    "ToolAuthorization",
    "ToolAuthorizer",
    "create_framework_integration",
    "list_framework_capabilities",
    "run_all_framework_contracts",
    "run_no_bypass_contracts_for_framework",
    "supported_framework_ids",
]
