"""RAI-WP14 OWASP Agentic Top 10 verification mapping tests."""

from __future__ import annotations

from pathlib import Path

from rai_gateway.owasp_agentic import (
    AGENTIC_TOP10,
    CoverageStatus,
    build_owasp_agentic_mapping,
)
from rai_gateway.owasp_agentic.catalog import category_ids
from rai_gateway.owasp_agentic.evidence import EVIDENCE_PLANS, module_present
from rai_gateway.owasp_agentic.mapper import assert_complete_catalog

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_catalog_has_exactly_asi01_to_asi10() -> None:
    assert_complete_catalog()
    assert category_ids() == tuple(f"ASI{i:02d}" for i in range(1, 11))
    assert len(AGENTIC_TOP10) == 10
    assert len(EVIDENCE_PLANS) == 10


def test_mapping_report_never_claims_certification() -> None:
    report = build_owasp_agentic_mapping(repo_root=REPO_ROOT)
    assert report.certification_claim is False
    assert (
        "certification" in report.notes.lower() or "not claim" in report.notes.lower()
    )
    payload = report.to_dict()
    assert payload["certification_claim"] is False
    assert set(payload["counts"]) == {"FULL", "PARTIAL", "MISSING"}


def test_mapping_covers_all_ten_categories() -> None:
    report = build_owasp_agentic_mapping(repo_root=REPO_ROOT)
    assert [c.category_id for c in report.categories] == [
        f"ASI{i:02d}" for i in range(1, 11)
    ]
    for row in report.categories:
        assert row.status in CoverageStatus
        assert row.rationale
        assert row.evidence


def test_wp13_stack_marks_message_and_handoff_categories_present() -> None:
    """On the WP13 stack, ASI01/ASI06/ASI07 should not be MISSING."""
    report = build_owasp_agentic_mapping(repo_root=REPO_ROOT)
    by_id = report.by_id()
    assert module_present("rai_gateway.message_interception")
    assert module_present("rai_gateway.delegation_interception")
    assert module_present("rai_gateway.policy_redteam")
    assert by_id["ASI01"].status in {CoverageStatus.FULL, CoverageStatus.PARTIAL}
    assert by_id["ASI06"].status in {CoverageStatus.FULL, CoverageStatus.PARTIAL}
    assert by_id["ASI07"].status in {CoverageStatus.FULL, CoverageStatus.PARTIAL}


def test_missing_wp11_wp15_modules_surface_as_blockers() -> None:
    report = build_owasp_agentic_mapping(repo_root=REPO_ROOT)
    by_id = report.by_id()
    # These packages may be absent on the WP13-only tree.
    if not module_present("rai_gateway.mcp_security"):
        assert by_id["ASI04"].status in {
            CoverageStatus.PARTIAL,
            CoverageStatus.MISSING,
        }
        assert any("mcp_security" in b for b in by_id["ASI04"].blockers)
    if not module_present("rai_gateway.audit_integrity"):
        assert by_id["ASI10"].status in {
            CoverageStatus.PARTIAL,
            CoverageStatus.MISSING,
        }
        assert any("audit_integrity" in b for b in by_id["ASI10"].blockers)


def test_doc_file_exists_for_mapping_guide() -> None:
    path = REPO_ROOT / "docs/security/OWASP_AGENTIC_TOP10_MAPPING.md"
    assert path.is_file()
    text = path.read_text(encoding="utf-8").lower()
    assert "certification claim" in text and "false" in text
    assert "asi01" in text and "asi10" in text
