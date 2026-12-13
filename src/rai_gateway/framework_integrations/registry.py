"""Catalog of supported native framework integrations (RAI-WP26)."""

from __future__ import annotations

from rai_gateway.agent_control.domain import ControlOperation
from rai_gateway.framework_integrations.base import FrameworkIntegration
from rai_gateway.framework_integrations.bypass import BypassGuard
from rai_gateway.framework_integrations.crewai import CrewAIIntegration
from rai_gateway.framework_integrations.domain import FrameworkCapability, FrameworkId
from rai_gateway.framework_integrations.google_adk import GoogleAdkIntegration
from rai_gateway.framework_integrations.langgraph import LangGraphIntegration
from rai_gateway.framework_integrations.microsoft_agent import MicrosoftAgentIntegration
from rai_gateway.framework_integrations.openai_agents import OpenAIAgentsIntegration
from rai_gateway.framework_integrations.protocol import ControlEvaluator

_ACS_OPS = frozenset(
    {
        ControlOperation.MESSAGE.value,
        ControlOperation.HANDOFF.value,
        ControlOperation.TOOL_HOOK.value,
    }
)

FRAMEWORK_CAPABILITIES: tuple[FrameworkCapability, ...] = (
    FrameworkCapability(
        framework=FrameworkId.OPENAI_AGENTS.value,
        display_name="OpenAI Agents SDK",
        supported_events=OpenAIAgentsIntegration.supported_events,
        acs_operations=_ACS_OPS,
        docs_anchor="openai-agents-sdk",
    ),
    FrameworkCapability(
        framework=FrameworkId.LANGGRAPH.value,
        display_name="LangGraph",
        supported_events=LangGraphIntegration.supported_events,
        acs_operations=_ACS_OPS,
        docs_anchor="langgraph",
    ),
    FrameworkCapability(
        framework=FrameworkId.GOOGLE_ADK.value,
        display_name="Google ADK",
        supported_events=GoogleAdkIntegration.supported_events,
        acs_operations=_ACS_OPS,
        docs_anchor="google-adk",
    ),
    FrameworkCapability(
        framework=FrameworkId.CREWAI.value,
        display_name="CrewAI",
        supported_events=CrewAIIntegration.supported_events,
        acs_operations=_ACS_OPS,
        docs_anchor="crewai",
    ),
    FrameworkCapability(
        framework=FrameworkId.MICROSOFT_AGENT.value,
        display_name="Microsoft Agent Framework",
        supported_events=MicrosoftAgentIntegration.supported_events,
        acs_operations=_ACS_OPS,
        docs_anchor="microsoft-agent-framework",
    ),
)

_INTEGRATION_TYPES: dict[str, type[FrameworkIntegration]] = {
    FrameworkId.OPENAI_AGENTS.value: OpenAIAgentsIntegration,
    FrameworkId.LANGGRAPH.value: LangGraphIntegration,
    FrameworkId.GOOGLE_ADK.value: GoogleAdkIntegration,
    FrameworkId.CREWAI.value: CrewAIIntegration,
    FrameworkId.MICROSOFT_AGENT.value: MicrosoftAgentIntegration,
}


def list_framework_capabilities() -> list[FrameworkCapability]:
    return list(FRAMEWORK_CAPABILITIES)


def supported_framework_ids() -> frozenset[str]:
    return frozenset(_INTEGRATION_TYPES.keys())


def create_framework_integration(
    framework: str,
    evaluator: ControlEvaluator,
    *,
    guard: BypassGuard | None = None,
    **kwargs,
) -> FrameworkIntegration:
    key = str(framework or "").strip().lower()
    cls = _INTEGRATION_TYPES.get(key)
    if cls is None:
        raise KeyError(f"Unsupported framework integration: {framework!r}")
    return cls(evaluator, guard=guard, **kwargs)
