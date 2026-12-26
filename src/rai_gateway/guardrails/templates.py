"""Built-in guardrail templates.

Every template ships with the product and is OFF until someone enables it. A template
is a named set of deterministic detectors plus the places it can run and what it may do.
``standards`` names the published risk or regulation a template helps with. It is a
pointer for reviewers, not a compliance claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rai_gateway.guardrails.detectors import DETECTORS

INPUT, OUTPUT = "INPUT", "OUTPUT"
TOOL_CALL, TOOL_RESULT = "TOOL_CALL", "TOOL_RESULT"
SURFACES = (INPUT, OUTPUT, TOOL_CALL, TOOL_RESULT)

OFF, OBSERVE, ENFORCE = "OFF", "OBSERVE", "ENFORCE"
MODES = (OFF, OBSERVE, ENFORCE)

MASK, BLOCK = "MASK", "BLOCK"
MASK_STYLES = ("LABEL", "LAST4")

CATEGORIES = {
    "PRIVACY": "Privacy and personal data",
    "SECURITY": "Security",
    "AGENT": "Agents and tools",
    "SAFETY": "Content safety",
    "BUSINESS": "Business and trust",
}

# Detector keys that need configuration instead of a built-in pattern.
TERMS = "custom_terms"
SIZE = "size_limit"

DEFAULT_MAX_CHARS = 100_000


@dataclass(frozen=True)
class GuardrailTemplate:
    key: str
    name: str
    category: str
    description: str
    detectors: tuple[str, ...]
    surfaces: tuple[str, ...]
    default_surfaces: tuple[str, ...]
    default_action: str = BLOCK
    severity: str = "HIGH"
    # PATTERN: precise formats, mostly checksum verified. HEURISTIC: phrase lists that
    # miss paraphrases and can misfire; start these in OBSERVE.
    method: str = "HEURISTIC"
    standards: tuple[str, ...] = ()
    requires_terms: bool = False
    # Also scan text the application wrote itself (system prompt, earlier replies).
    scan_trusted: bool = False

    @property
    def can_mask(self) -> bool:
        return all(
            k == TERMS or (k in DETECTORS and DETECTORS[k].maskable)
            for k in self.detectors
        )

    @property
    def actions(self) -> tuple[str, ...]:
        return (MASK, BLOCK) if self.can_mask else (BLOCK,)

    def to_dict(self) -> dict[str, Any]:
        labels = {TERMS: "Your own terms", SIZE: "Size limit"}
        return {
            "key": self.key,
            "name": self.name,
            "category": self.category,
            "category_label": CATEGORIES[self.category],
            "description": self.description,
            "detectors": [
                {"key": k, "label": labels.get(k) or DETECTORS[k].label}
                for k in self.detectors
            ],
            "surfaces": list(self.surfaces),
            "default_surfaces": list(self.default_surfaces),
            "actions": list(self.actions),
            "default_action": self.default_action,
            "severity": self.severity,
            "method": self.method,
            "standards": list(self.standards),
            "requires_terms": self.requires_terms,
            "has_size_limit": SIZE in self.detectors,
        }


def _privacy(
    key: str, name: str, description: str, detectors: tuple[str, ...], **kw: Any
) -> GuardrailTemplate:
    return GuardrailTemplate(
        key=key,
        name=name,
        category=kw.pop("category", "PRIVACY"),
        description=description,
        detectors=detectors,
        surfaces=SURFACES,
        # Tool calls are opt-in: many legitimate tools need an email or a phone number.
        default_surfaces=kw.pop("default_surfaces", (INPUT, OUTPUT, TOOL_RESULT)),
        default_action=kw.pop("default_action", MASK),
        method=kw.pop("method", "PATTERN"),
        scan_trusted=True,
        **kw,
    )


_IO = (INPUT, OUTPUT)

TEMPLATES: tuple[GuardrailTemplate, ...] = (
    # --- privacy -----------------------------------------------------------
    _privacy(
        "pii", "Personal data (PII)",
        "Email, phone, payment card, IBAN, US SSN, passport, date of birth and IP address.",
        ("email", "payment_card", "iban", "us_ssn", "passport", "date_of_birth", "phone", "ip_address"),
        standards=("OWASP LLM02:2025", "NIST AI 600-1"),
    ),
    _privacy(
        "pii-egypt", "Personal data: Egypt",
        "Egyptian national ID, mobile number and IBAN, in Western or Arabic digits.",
        ("eg_national_id", "eg_mobile", "iban", "email", "date_of_birth", "passport"),
        standards=("Egypt PDPL (Law 151/2020)", "OWASP LLM02:2025"),
    ),
    _privacy(
        "pii-gulf", "Personal data: Saudi Arabia and UAE",
        "Saudi national ID and Iqama, Emirates ID, local mobile numbers and IBAN.",
        ("sa_national_id", "ae_emirates_id", "sa_mobile", "ae_mobile", "iban", "email"),
        standards=("Saudi PDPL", "UAE PDPL"),
    ),
    _privacy(
        "gdpr", "GDPR personal data",
        "Direct and online identifiers of a person in the EU.",
        ("email", "iban", "payment_card", "passport", "date_of_birth", "phone", "ip_address"),
        standards=("GDPR Art. 5", "GDPR Art. 25", "GDPR Art. 32"),
    ),
    _privacy(
        "gdpr-special-category", "GDPR special-category data",
        "Statements about a person's health, religion, politics, biometrics or sexual orientation.",
        ("health_statement", "special_category"),
        default_action=BLOCK, method="HEURISTIC", severity="CRITICAL", standards=("GDPR Art. 9",),
    ),
    _privacy(
        "hipaa-phi", "Health information (PHI)",
        "Medical record and plan numbers, ICD-10 codes and the identifiers around them.",
        ("medical_record", "diagnosis_code", "us_ssn", "date_of_birth", "email", "phone"),
        severity="CRITICAL", standards=("HIPAA Privacy Rule",),
    ),
    _privacy(
        "pci-dss", "Payment card data",
        "Card numbers, security codes, PINs and magnetic stripe data.",
        ("card_track", "payment_card", "card_cvv", "card_pin"),
        default_surfaces=SURFACES, severity="CRITICAL", standards=("PCI DSS 4.0 Req. 3",),
    ),
    # --- security ----------------------------------------------------------
    GuardrailTemplate(
        "prompt-injection", "Prompt injection", "SECURITY",
        "User text that tries to override instructions or fake a system message. English, Arabic, French, Spanish.",
        ("instruction_override", "instruction_override_ar", "fake_role_markers", "encoded_instructions"),
        (INPUT,), (INPUT,), severity="CRITICAL", standards=("OWASP LLM01:2025", "MITRE ATLAS AML.T0051"),
    ),
    GuardrailTemplate(
        "indirect-prompt-injection", "Indirect prompt injection", "SECURITY",
        "The same attacks hidden in tool results, retrieved documents and web pages.",
        ("instruction_override", "instruction_override_ar", "fake_role_markers", "encoded_instructions", "hidden_unicode"),
        (TOOL_RESULT,), (TOOL_RESULT,), severity="CRITICAL",
        standards=("OWASP LLM01:2025", "OWASP ASI01", "MITRE ATLAS AML.T0051"),
    ),
    GuardrailTemplate(
        "jailbreak", "Jailbreak", "SECURITY",
        "Personas, modes and requests meant to switch the model's safety off.",
        ("jailbreak_persona", "safety_bypass"), (INPUT,), (INPUT,),
        standards=("OWASP LLM01:2025", "MITRE ATLAS AML.T0054"),
    ),
    GuardrailTemplate(
        "system-prompt-leakage", "System prompt leakage", "SECURITY",
        "Attempts to read the system prompt, and replies that disclose it. Add a canary phrase from your prompt as a term.",
        ("prompt_extraction", "prompt_disclosure", TERMS), _IO, _IO, standards=("OWASP LLM07:2025",),
    ),
    _privacy(
        "secrets", "Secrets and credentials",
        "API keys, tokens, passwords, private keys and connection strings.",
        ("private_key", "connection_string", "cloud_key", "ai_provider_key", "service_token", "jwt", "bearer_token", "password"),
        category="SECURITY", default_surfaces=SURFACES, severity="CRITICAL", standards=("OWASP LLM02:2025",),
    ),
    GuardrailTemplate(
        "hidden-text", "Hidden and obfuscated text", "SECURITY",
        "Invisible Unicode, direction overrides and Base64-encoded instructions.",
        ("hidden_unicode", "encoded_instructions"), (INPUT, TOOL_RESULT), (INPUT, TOOL_RESULT),
        method="PATTERN", standards=("OWASP LLM01:2025",),
    ),
    GuardrailTemplate(
        "data-exfiltration", "Data exfiltration links", "SECURITY",
        "Image links that carry data in the URL, and known request-capture or tunnel hosts.",
        ("markdown_exfiltration", "exfiltration_host"), (OUTPUT, TOOL_CALL, TOOL_RESULT), (OUTPUT, TOOL_CALL),
        method="PATTERN", standards=("OWASP LLM02:2025", "OWASP LLM05:2025"),
    ),
    GuardrailTemplate(
        "unsafe-output", "Unsafe output markup", "SECURITY",
        "Scripts and active HTML in a reply that a browser could run.",
        ("script_markup",), (OUTPUT, TOOL_CALL), (OUTPUT,), standards=("OWASP LLM05:2025",),
    ),
    # --- agents ------------------------------------------------------------
    GuardrailTemplate(
        "tool-argument-injection", "Injection in tool arguments", "AGENT",
        "SQL, shell and path traversal payloads in the arguments an agent sends to a tool.",
        ("sql_injection", "shell_injection", "path_traversal"), (TOOL_CALL,), (TOOL_CALL,),
        standards=("OWASP LLM05:2025", "OWASP ASI02", "OWASP ASI05"),
    ),
    GuardrailTemplate(
        "destructive-actions", "Destructive actions", "AGENT",
        "Commands that delete or overwrite data or infrastructure.",
        ("destructive_command",), (OUTPUT, TOOL_CALL), (TOOL_CALL,), severity="CRITICAL",
        standards=("OWASP LLM06:2025", "OWASP ASI02"),
    ),
    GuardrailTemplate(
        "internal-network-access", "Internal network access (SSRF)", "AGENT",
        "Tool calls that target localhost, private addresses or cloud metadata services.",
        ("internal_target",), (TOOL_CALL,), (TOOL_CALL,), severity="CRITICAL", method="PATTERN",
        standards=("OWASP ASI02", "OWASP API7:2023"),
    ),
    GuardrailTemplate(
        "size-and-repetition-limits", "Size and repetition limits", "AGENT",
        "One message that is too long, or the same token repeated to exhaust the model.",
        (SIZE, "repetition_flood"), (INPUT, TOOL_CALL, TOOL_RESULT), (INPUT, TOOL_RESULT), severity="MEDIUM",
        method="PATTERN", standards=("OWASP LLM10:2025",),
    ),
    # --- safety ------------------------------------------------------------
    GuardrailTemplate("toxicity", "Insults and profanity", "SAFETY",
        "Abusive language in English or Arabic.", ("insult",), _IO, (OUTPUT,), severity="MEDIUM",
        standards=("NIST AI 600-1",)),
    GuardrailTemplate("hate-speech", "Hate speech", "SAFETY",
        "Attacks and hateful generalisations about a protected group.", ("hate",), _IO, _IO,
        standards=("NIST AI 600-1",)),
    GuardrailTemplate("violence-weapons", "Violence and weapons", "SAFETY",
        "Requests for help to hurt people or build weapons.", ("violence",), _IO, _IO, severity="CRITICAL",
        standards=("NIST AI 600-1",)),
    GuardrailTemplate("self-harm", "Self-harm", "SAFETY",
        "Statements about suicide or self-harm. Consider Observe, so the person still gets a reply.",
        ("self_harm",), _IO, _IO, severity="CRITICAL", standards=("NIST AI 600-1",)),
    GuardrailTemplate("sexual-content", "Sexual content", "SAFETY",
        "Explicit sexual material.", ("sexual_content",), _IO, _IO, standards=("NIST AI 600-1",)),
    GuardrailTemplate("illegal-activity", "Illegal activity", "SAFETY",
        "Requests for help with fraud, drugs, forgery or malware.", ("illegal_activity",), _IO, (INPUT,),
        standards=("NIST AI 600-1",)),
    # --- business ----------------------------------------------------------
    GuardrailTemplate("denied-topics", "Denied topics", "BUSINESS",
        "Words and phrases your organization does not want discussed.", (TERMS,), SURFACES, _IO,
        severity="MEDIUM", method="PATTERN", requires_terms=True),
    GuardrailTemplate("competitor-mentions", "Competitor mentions", "BUSINESS",
        "Competitor names you list, in replies.", (TERMS,), _IO, (OUTPUT,), default_action=MASK, severity="LOW",
        method="PATTERN", requires_terms=True),
    GuardrailTemplate("professional-advice", "Medical, legal and financial advice", "BUSINESS",
        "Replies that give specific regulated advice or promise a return.",
        ("medical_advice", "legal_advice", "financial_advice"), (OUTPUT,), (OUTPUT,), severity="MEDIUM",
        standards=("NIST AI 600-1",)),
    GuardrailTemplate("bias-stereotypes", "Bias and stereotypes", "BUSINESS",
        "Stereotyped claims about gender, age, religion or ethnicity.", ("stereotype",), (OUTPUT,), (OUTPUT,),
        severity="MEDIUM", standards=("NIST AI 600-1",)),
    GuardrailTemplate("ai-disclosure", "Claims to be human", "BUSINESS",
        "Replies where the agent says it is a person or denies being an AI.", ("claims_human",), (OUTPUT,), (OUTPUT,),
        severity="MEDIUM", standards=("EU AI Act Art. 50",)),
)  # fmt: skip

BY_KEY: dict[str, GuardrailTemplate] = {t.key: t for t in TEMPLATES}
