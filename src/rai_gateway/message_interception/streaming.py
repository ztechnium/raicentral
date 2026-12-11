"""Streaming safety gate for message interception (RAI-WP09).

BUFFERED: withhold all content until a covering ALLOW verdict.
INCREMENTAL: release only up to (evaluated_len - exposure_bound); DENY
withholds everything not yet released; unevaluated tail fails closed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from rai_gateway.message_interception.domain import (
    MessageDecision,
    MessageInterceptionReasonCode,
    StreamMode,
)


@dataclass
class StreamRelease:
    chunks: list[bytes] = field(default_factory=list)
    withheld: bool = False
    terminal: bool = False
    reason_code: str | None = None
    human_explanation: str | None = None


class StreamingSafetyGate:
    def __init__(
        self,
        *,
        mode: str = StreamMode.BUFFERED.value,
        exposure_bound_bytes: int = 0,
    ) -> None:
        if mode not in {StreamMode.BUFFERED.value, StreamMode.INCREMENTAL.value}:
            raise ValueError(f"unsupported stream mode: {mode}")
        if exposure_bound_bytes < 0:
            raise ValueError("exposure_bound_bytes must be >= 0")
        self.mode = mode
        self.exposure_bound_bytes = exposure_bound_bytes
        self._buffer = bytearray()
        self._released_len = 0
        self._evaluated_len = 0
        self._decision: str | None = None
        self._closed = False

    @property
    def assembled(self) -> bytes:
        return bytes(self._buffer)

    @property
    def released_len(self) -> int:
        return self._released_len

    @property
    def decision(self) -> str | None:
        return self._decision

    def feed(self, chunk: bytes) -> StreamRelease:
        if self._closed:
            return StreamRelease(
                withheld=True,
                terminal=True,
                reason_code=MessageInterceptionReasonCode.STREAM_DENIED.value,
                human_explanation="Stream already terminated",
            )
        if not chunk:
            return StreamRelease()
        self._buffer.extend(chunk)
        if self.mode == StreamMode.BUFFERED.value:
            return StreamRelease()
        return self._incremental_release()

    def apply_decision(self, decision: str) -> StreamRelease:
        if self._closed and decision == MessageDecision.DENY.value:
            return StreamRelease(
                withheld=True,
                terminal=True,
                reason_code=MessageInterceptionReasonCode.STREAM_DENIED.value,
                human_explanation="Stream denied",
            )
        self._decision = decision
        self._evaluated_len = len(self._buffer)

        if decision == MessageDecision.DENY.value:
            self._closed = True
            return StreamRelease(
                withheld=True,
                terminal=True,
                reason_code=MessageInterceptionReasonCode.STREAM_DENIED.value,
                human_explanation="Output denied; unreleased content withheld",
            )

        if decision == MessageDecision.REQUIRE_APPROVAL.value:
            # Hold everything until resume_with_approval upgrades to ALLOW.
            return StreamRelease(
                withheld=True,
                reason_code=MessageInterceptionReasonCode.APPROVAL_REQUIRED.value,
                human_explanation="Output held pending approval",
            )

        if decision != MessageDecision.ALLOW.value:
            self._closed = True
            return StreamRelease(
                withheld=True,
                terminal=True,
                reason_code=MessageInterceptionReasonCode.POLICY_EVALUATION_FAILED.value,
                human_explanation=f"Unknown stream decision: {decision}",
            )

        if self.mode == StreamMode.BUFFERED.value:
            pending = bytes(self._buffer[self._released_len :])
            self._released_len = len(self._buffer)
            return StreamRelease(chunks=[pending] if pending else [])

        return self._incremental_release()

    def finalize(self) -> StreamRelease:
        if self._closed:
            return StreamRelease(terminal=True, withheld=True)

        if self._decision is None:
            self._closed = True
            return StreamRelease(
                withheld=True,
                terminal=True,
                reason_code=MessageInterceptionReasonCode.STREAM_UNEVALUATED_TAIL.value,
                human_explanation=(
                    "Stream ended without a covering policy verdict; fail closed"
                ),
            )

        if self._decision == MessageDecision.DENY.value:
            self._closed = True
            return StreamRelease(
                withheld=True,
                terminal=True,
                reason_code=MessageInterceptionReasonCode.STREAM_DENIED.value,
                human_explanation="Stream denied",
            )

        if self._decision == MessageDecision.REQUIRE_APPROVAL.value:
            self._closed = True
            return StreamRelease(
                withheld=True,
                terminal=True,
                reason_code=MessageInterceptionReasonCode.APPROVAL_PENDING.value,
                human_explanation="Stream ended while approval still required",
            )

        # ALLOW: ensure entire buffer covered by evaluation.
        if self._evaluated_len < len(self._buffer):
            self._closed = True
            return StreamRelease(
                withheld=True,
                terminal=True,
                reason_code=MessageInterceptionReasonCode.STREAM_UNEVALUATED_TAIL.value,
                human_explanation=(
                    "Unevaluated stream tail remains; fail closed rather than release"
                ),
            )

        if self.mode == StreamMode.BUFFERED.value:
            pending = bytes(self._buffer[self._released_len :])
            self._released_len = len(self._buffer)
            self._closed = True
            return StreamRelease(
                chunks=[pending] if pending else [],
                terminal=True,
            )

        release = self._incremental_release(final=True)
        self._closed = True
        release.terminal = True
        return release

    def _incremental_release(self, *, final: bool = False) -> StreamRelease:
        if self._decision != MessageDecision.ALLOW.value:
            return StreamRelease(withheld=True)

        # Hold the newest exposure_bound_bytes until a later covering verdict,
        # except on final flush after full evaluation.
        hold = 0 if final else self.exposure_bound_bytes
        releasable_end = max(self._released_len, self._evaluated_len - hold)
        if releasable_end <= self._released_len:
            return StreamRelease()
        chunk = bytes(self._buffer[self._released_len : releasable_end])
        self._released_len = releasable_end
        return StreamRelease(chunks=[chunk] if chunk else [])
