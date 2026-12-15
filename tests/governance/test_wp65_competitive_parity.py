"""RAI-WP65: competitive parity catalog — 12 competitors, gaps, no parity claims."""

from __future__ import annotations

from rai_gateway.governance.competitive_parity import (
    COMPETITORS,
    FORBIDDEN_CLAIM_PHRASES,
    build_competitive_parity_report,
    validate_catalog,
)


def test_exactly_twelve_named_competitors():
    assert len(COMPETITORS) == 12
    report = build_competitive_parity_report()
    assert report["competitor_count"] == 12
    assert len(report["competitors"]) == 12
    ids = [c["id"] for c in report["competitors"]]
    assert len(set(ids)) == 12


def test_categories_map_dependency_wps():
    report = build_competitive_parity_report()
    wps = {c["wp"] for c in report["categories"]}
    expected = {
        "RAI-WP19",
        "RAI-WP21",
        "RAI-WP23",
        "RAI-WP24",
        "RAI-WP25",
        "RAI-WP26",
        "RAI-WP31",
        "RAI-WP37",
        "RAI-WP64",
    }
    assert wps == expected


def test_licensing_and_capabilities_complete():
    report = build_competitive_parity_report()
    cat_ids = {c["id"] for c in report["categories"]}
    for competitor in report["competitors"]:
        assert competitor["license"].strip()
        assert set(competitor["capabilities"].keys()) == cat_ids
        for cell in competitor["capabilities"].values():
            assert cell["status"] in {
                "PRESENT",
                "PARTIAL",
                "GAP",
                "NOT_APPLICABLE",
            }
            assert cell["note"].strip()


def test_no_unsupported_parity_claims():
    report = build_competitive_parity_report()
    assert report["parity_claim"] is False
    assert report["certification_claim"] is False
    assert report["raicentral"]["parity_claim"] is False
    assert validate_catalog(report) == []


def test_forbidden_claim_phrases_rejected_negative():
    report = build_competitive_parity_report()
    poisoned = dict(report)
    poisoned["disclaimer"] = report["disclaimer"] + " Full feature parity with LiteLLM."
    errors = validate_catalog(poisoned)
    assert errors
    assert any("Forbidden claim" in e for e in errors)

    # Ensure the forbidden list itself is non-empty (negative path harness).
    assert FORBIDDEN_CLAIM_PHRASES
    assert "full feature parity" in FORBIDDEN_CLAIM_PHRASES


def test_documented_gaps_present():
    report = build_competitive_parity_report()
    assert len(report["documented_gaps"]) >= 3
    # Gaps must acknowledge CE is not a pure proxy clone.
    joined = " ".join(report["documented_gaps"]).lower()
    assert "gateway" in joined or "proxy" in joined
