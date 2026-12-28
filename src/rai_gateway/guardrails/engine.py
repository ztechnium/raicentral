"""Evaluate text and provider-native JSON against the enabled guardrail templates."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from rai_gateway.guardrails.detectors import (
    DETECTORS,
    PreparedText,
    Span,
    fold_digits,
    normalize_text,
    replace_spans,
)
from rai_gateway.guardrails.templates import (
    BLOCK,
    DEFAULT_MAX_CHARS,
    ENFORCE,
    INPUT,
    MASK,
    OBSERVE,
    OUTPUT,
    SIZE,
    TERMS,
    TOOL_CALL,
    TOOL_RESULT,
    GuardrailTemplate,
)

ALLOW = "ALLOW"


@dataclass(frozen=True)
class ActiveGuardrail:
    """One enabled template with its resolved configuration."""

    template: GuardrailTemplate
    mode: str
    action: str
    surfaces: frozenset[str]
    detectors: tuple[str, ...]
    mask_style: str = "LABEL"
    terms: tuple[str, ...] = ()
    allow_terms: tuple[str, ...] = ()
    max_chars: int = DEFAULT_MAX_CHARS


@dataclass
class Finding:
    """What fired and how often. Matched text is never kept."""

    template_key: str
    template_name: str
    detector: str
    label: str
    surface: str
    severity: str
    mode: str
    action: str
    count: int = 1

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Outcome:
    decision: str = ALLOW
    findings: list[Finding] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return self.decision == BLOCK

    @property
    def template_keys(self) -> list[str]:
        """Templates that enforced something."""
        return list(
            dict.fromkeys(f.template_key for f in self.findings if f.mode == ENFORCE)
        )

    @property
    def blocking_names(self) -> list[str]:
        return list(
            dict.fromkeys(
                f.template_name
                for f in self.findings
                if f.mode == ENFORCE and f.action == BLOCK
            )
        )

    def add(self, finding: Finding) -> None:
        for known in self.findings:
            if (
                known.template_key == finding.template_key
                and known.detector == finding.detector
                and known.surface == finding.surface
            ):
                known.count += finding.count
                break
        else:
            self.findings.append(finding)
        if finding.mode == ENFORCE and self.decision != BLOCK:
            self.decision = finding.action

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "findings": [f.to_dict() for f in self.findings],
        }


class GuardrailEngine:
    def __init__(
        self, active: Iterable[ActiveGuardrail], *, can_mask: bool = True
    ) -> None:
        self._active = [g for g in active if g.mode in (OBSERVE, ENFORCE)]
        # Where the caller cannot rewrite the text, MASK becomes BLOCK: a guardrail that
        # is on must never let the data through.
        self._can_mask = can_mask
        self.outcome = Outcome()

    @property
    def enabled(self) -> bool:
        return bool(self._active)

    def text(self, text: str, surface: str, *, trusted: bool = False) -> str:
        """Record findings for ``text`` and return it with enforced masks applied."""
        if not text:
            return text
        masks: list[tuple[Span, str]] = []
        prepared = PreparedText(text)
        for guard in self._active:
            if surface not in guard.surfaces:
                continue
            if trusted and not guard.template.scan_trusted:
                continue
            for key in guard.detectors:
                spans, label = self._find(guard, key, prepared)
                if not spans:
                    continue
                action = guard.action
                if action == MASK and not self._can_mask:
                    action = BLOCK
                self.outcome.add(
                    Finding(
                        template_key=guard.template.key,
                        template_name=guard.template.name,
                        detector=key,
                        label=label,
                        surface=surface,
                        severity=guard.template.severity,
                        mode=guard.mode,
                        action=action,
                        count=len(spans),
                    )
                )
                if guard.mode == ENFORCE and action == MASK:
                    masks.extend(
                        (span, _replacement(key, guard, text[span[0] : span[1]]))
                        for span in spans
                    )
        return replace_spans(text, masks) if masks else text

    @staticmethod
    def _find(
        guard: ActiveGuardrail, key: str, prepared: PreparedText
    ) -> tuple[list[Span], str]:
        text = prepared.text
        if key == SIZE:
            over = len(text) > guard.max_chars
            return ([(0, len(text))] if over else []), "Size limit"
        if key == TERMS:
            return _find_terms(text, guard.terms), "Your own terms"
        detector = DETECTORS[key]
        spans = prepared.spans(detector)
        if spans and guard.allow_terms:
            source = prepared.normalized if detector.normalized else text
            allowed = {normalize_text(t) for t in guard.allow_terms}
            spans = [
                s for s in spans if normalize_text(source[s[0] : s[1]]) not in allowed
            ]
        return spans, detector.label


def _find_terms(text: str, terms: Iterable[str]) -> list[Span]:
    """Whole-word, case-insensitive literal matches (terms are never regexes)."""
    # Lower-casing can change the length of a few characters; keep offsets 1:1.
    hay = "".join(c.lower() if len(c.lower()) == 1 else c for c in fold_digits(text))
    spans: list[Span] = []
    for term in terms:
        needle = fold_digits(term).lower()
        start = hay.find(needle) if needle else -1
        while start != -1:
            end = start + len(needle)
            left = start == 0 or not (hay[start - 1].isalnum() and needle[0].isalnum())
            right = end == len(hay) or not (hay[end].isalnum() and needle[-1].isalnum())
            if left and right:
                spans.append((start, end))
            start = hay.find(needle, end)
    return spans


def _replacement(key: str, guard: ActiveGuardrail, matched: str) -> str:
    if key == TERMS:
        return "[REMOVED]"
    detector = DETECTORS[key]
    if guard.mask_style == "LAST4" and detector.partial_ok:
        tail = [c for c in matched if c.isalnum()][-4:]
        return f"****{''.join(tail)}"
    return detector.placeholder


# --- provider-native JSON ---------------------------------------------------

# Protocol fields and binary payloads: rewriting these would break the call.
_SKIP = frozenset(
    """type role id object model name status tool_use_id tool_call_id call_id toolUseId item_id
    previous_response_id finish_reason stop_reason finishReason stopReason media_type mime_type
    mimeType format detail signature thoughtSignature encrypted_content b64_json bytes embedding
    embeddings image_url image imageUrl inlineData inline_data fileData file_data file_id input_audio
    audio tools functions toolConfig tool_config tool_choice toolChoice function_call_mode
    response_format responseFormat responseSchema response_schema text_format usage usageMetadata
    system_fingerprint service_tier modelVersion responseId response_id logprobs cachedContent
    cache_control thinking redacted_thinking reasoningContent""".split()
)
_TRUSTED_ROLES = frozenset({"system", "developer", "assistant", "model"})
_TOOL_ROLES = frozenset({"tool", "function"})
_TRUSTED_KEYS = frozenset(
    {"system", "instructions", "systemInstruction", "system_instruction", "preamble"}
)
_RESULT_TYPES = frozenset(
    {
        "tool_result",
        "function_call_output",
        "web_search_tool_result",
        "mcp_tool_result",
        "mcp_call_output",
        "computer_call_output",
    }
)
_RESULT_KEYS = frozenset({"toolResult", "functionResponse", "function_response"})
_CALL_KEYS = frozenset({"arguments", "args", "partial_json"})
_CALL_PARENTS = frozenset({"toolUse", "functionCall", "function_call"})


class JsonScanner:
    """Walk a provider request or response, scanning only human or tool text.

    The same walk detects and rewrites, so nothing can be detected in one place and
    left unmasked in another. Reasoning blocks are skipped: providers sign them and
    reject a modified copy.
    """

    def __init__(self, engine: GuardrailEngine, *, response: bool) -> None:
        self._engine = engine
        self._response = response
        self._default = OUTPUT if response else INPUT
        self.changed = False

    def scan(self, body: Any) -> Any:
        return self._walk(body, None, self._default, trusted=False, free=False)

    def _text(self, value: str, surface: str, trusted: bool) -> str:
        out = self._engine.text(value, surface, trusted=trusted)
        self.changed = self.changed or out != value
        return out

    def _walk(
        self, node: Any, key: str | None, surface: str, *, trusted: bool, free: bool
    ) -> Any:
        if isinstance(node, str):
            if key in _CALL_KEYS:
                return self._arguments(node, surface, trusted)
            return self._text(node, surface, trusted)
        if isinstance(node, bool) or node is None:
            return node
        if isinstance(node, int) and free and abs(node) >= 10**8:
            raw = str(node)
            out = self._text(raw, surface, trusted)
            return node if out == raw else out
        if isinstance(node, list):
            return [
                self._walk(v, key, surface, trusted=trusted, free=free) for v in node
            ]
        if not isinstance(node, dict):
            return node

        if not free:
            if node.get("type") in ("thinking", "redacted_thinking", "reasoning"):
                return node
            if not self._response:
                role = node.get("role")
                if role in _TRUSTED_ROLES:
                    trusted = True
                elif role in _TOOL_ROLES:
                    surface, trusted = TOOL_RESULT, False
                elif role == "user":
                    surface, trusted = INPUT, False
            if node.get("type") in _RESULT_TYPES:
                surface, trusted = TOOL_RESULT, False
        result: dict[str, Any] = {}
        for k, v in node.items():
            if not free and k in _SKIP:
                result[k] = v
                continue
            s, t, f = surface, trusted, free
            if not free:
                if k in _TRUSTED_KEYS and not self._response:
                    t = True
                elif k in _RESULT_KEYS:
                    s, t, f = TOOL_RESULT, False, True
                elif k in _CALL_KEYS or (
                    k == "input"
                    and (node.get("type") in _CALL_TYPES or key in _CALL_PARENTS)
                ):
                    f = isinstance(v, (dict, list))
                    s = TOOL_CALL if self._response else surface
                elif k == "json" and isinstance(v, (dict, list)):
                    f = True
                elif k == "source" and isinstance(v, dict):
                    result[k] = (
                        {**v, "data": self._text(v["data"], s, t)}
                        if v.get("type") == "text" and isinstance(v.get("data"), str)
                        else v
                    )
                    continue
            result[k] = self._walk(v, k, s, trusted=t, free=f)
        return result

    def _arguments(self, raw: str, surface: str, trusted: bool) -> str:
        """Tool arguments sent as a JSON string: rewrite inside it and keep it valid."""
        try:
            parsed = json.loads(raw)
        except ValueError:
            return self._text(raw, surface, trusted)
        if not isinstance(parsed, (dict, list)):
            return self._text(raw, surface, trusted)
        before, self.changed = self.changed, False
        out = self._walk(parsed, None, surface, trusted=trusted, free=True)
        rewritten, self.changed = self.changed, before or self.changed
        return json.dumps(out, ensure_ascii=False) if rewritten else raw


_CALL_TYPES = frozenset(
    {"tool_use", "server_tool_use", "mcp_tool_use", "custom_tool_call"}
)


def scan_json_body(engine: GuardrailEngine, body: bytes, *, response: bool) -> bytes:
    """Scan a provider body. Returns the original bytes unless something was masked.

    Bodies that are not JSON (for example an audio upload) hold no readable text and
    pass through unchanged.
    """
    if not engine.enabled or not body:
        return body
    try:
        parsed = json.loads(body)
    except ValueError:
        return body
    scanner = JsonScanner(engine, response=response)
    out = scanner.scan(parsed)
    if not scanner.changed:
        return body
    if response:
        _drop_logprobs(out)
    return json.dumps(out, ensure_ascii=False).encode("utf-8")


def _drop_logprobs(body: Any) -> None:
    """Token log-probabilities repeat the text that was just masked."""
    if isinstance(body, dict):
        for key, value in body.items():
            if key in ("logprobs", "logprobsResult", "logprobs_result"):
                body[key] = None
            else:
                _drop_logprobs(value)
    elif isinstance(body, list):
        for item in body:
            _drop_logprobs(item)


def scan_value(engine: GuardrailEngine, value: Any, surface: str) -> Any:
    """Scan free-form data such as tool arguments or a tool result."""
    if not engine.enabled or value is None:
        return value
    return JsonScanner(engine, response=surface != INPUT)._walk(
        value, None, surface, trusted=False, free=True
    )
