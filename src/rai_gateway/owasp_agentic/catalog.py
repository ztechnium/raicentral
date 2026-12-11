"""OWASP Top 10 for Agentic Applications (2026) category catalog."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgenticCategory:
    id: str
    title: str
    summary: str


# Source: OWASP GenAI Agentic Security Initiative — Top 10 for Agentic Applications 2026
# (December 2025). Names kept aligned with the public OWASP list; this is a mapping
# aid, not a certification.
AGENTIC_TOP10: tuple[AgenticCategory, ...] = (
    AgenticCategory(
        id="ASI01",
        title="Agent Goal Hijack",
        summary="Attackers manipulate agent goals, planning, or decision pathways.",
    ),
    AgenticCategory(
        id="ASI02",
        title="Tool Misuse & Exploitation",
        summary="Legitimate tools are bent into harmful or out-of-policy actions.",
    ),
    AgenticCategory(
        id="ASI03",
        title="Identity & Privilege Abuse",
        summary="Stolen or over-scoped identities enable actions beyond intent.",
    ),
    AgenticCategory(
        id="ASI04",
        title="Agentic Supply Chain Vulnerabilities",
        summary="Poisoned MCP/tools, drift, or typosquatted components enter the runtime.",
    ),
    AgenticCategory(
        id="ASI05",
        title="Unexpected Code Execution (RCE)",
        summary="Natural-language or tool paths enable unintended code execution.",
    ),
    AgenticCategory(
        id="ASI06",
        title="Memory & Context Poisoning",
        summary="Persisted or injected context corrupts later agent behaviour.",
    ),
    AgenticCategory(
        id="ASI07",
        title="Insecure Inter-Agent Communication",
        summary="Spoofed or ungoverned A2A messages misdirect agent clusters.",
    ),
    AgenticCategory(
        id="ASI08",
        title="Cascading Failures",
        summary="One failure or false signal amplifies through automated pipelines.",
    ),
    AgenticCategory(
        id="ASI09",
        title="Human-Agent Trust Exploitation",
        summary="Convincing agent output tricks humans into harmful approvals.",
    ),
    AgenticCategory(
        id="ASI10",
        title="Rogue Agents",
        summary="Misaligned, concealed, or self-directed agent behaviour.",
    ),
)


def category_ids() -> tuple[str, ...]:
    return tuple(c.id for c in AGENTIC_TOP10)
