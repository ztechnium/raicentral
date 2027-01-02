"""Unit tests for risk state scoring."""

from __future__ import annotations

from rai_gateway.risk_intelligence.risk_state import level_from_score


def test_level_from_score_boundaries():
    assert level_from_score(0, 0) == "NONE"
    assert level_from_score(10, 0) == "LOW"
    assert level_from_score(30, 0) == "MEDIUM"
    assert level_from_score(50, 0) == "HIGH"
    assert level_from_score(80, 0) == "CRITICAL"
    assert level_from_score(50, 1) == "CRITICAL"


def test_apply_signals_matches_sequential_apply_signal(db_session, test_organization):
    import uuid
    from datetime import datetime, timezone

    from rai_gateway.registry.service import RegistryService
    from rai_gateway.risk_intelligence.repository import RiskIntelligenceRepository
    from rai_gateway.risk_intelligence.risk_state import RiskStateService

    reg = RegistryService(db_session)
    repo = RiskIntelligenceRepository(db_session)
    state_svc = RiskStateService(db_session)

    def _make_stack():
        sys_obj = reg.create_ai_system(
            system_key=f"rs-{uuid.uuid4().hex[:8]}", name="RS", created_by="t"
        )
        ag = reg.create_agent(
            sys_obj.id, agent_key=f"a-{uuid.uuid4().hex[:6]}", name="A", created_by="t"
        )
        ver = reg.create_agent_version(ag.id, created_by="t", risk_tier="MEDIUM")
        return sys_obj, ag, ver

    def _make_sig(sys_obj, ag, ver, sev):
        return repo.create_signal(
            ai_system_id=sys_obj.id,
            agent_id=ag.id,
            agent_version_id=ver.id,
            signal_type="POLICY_DENIED",
            source_type="RAI_AUTHORITATIVE",
            confidence=0.9,
            severity=sev,
            occurred_at=datetime.now(timezone.utc),
        )

    s1, a1, v1 = _make_stack()
    for sev in ("LOW", "MEDIUM", "HIGH"):
        state_svc.apply_signal(_make_sig(s1, a1, v1, sev))
    seq_state = repo.get_risk_state("AI_SYSTEM", str(s1.id))

    s2, a2, v2 = _make_stack()
    batch_sigs = [_make_sig(s2, a2, v2, sev) for sev in ("LOW", "MEDIUM", "HIGH")]
    state_svc.apply_signals(batch_sigs)
    bat_state = repo.get_risk_state("AI_SYSTEM", str(s2.id))

    import json

    assert bat_state.cumulative_score == seq_state.cumulative_score
    assert bat_state.current_level == seq_state.current_level
    assert bat_state.signal_count == seq_state.signal_count
    assert bat_state.high_severity_count == seq_state.high_severity_count
    norm_seq = json.dumps(seq_state.score_breakdown, sort_keys=True).replace(str(a1.id), "AGENT_ID")
    norm_bat = json.dumps(bat_state.score_breakdown, sort_keys=True).replace(str(a2.id), "AGENT_ID")
    assert norm_bat == norm_seq
