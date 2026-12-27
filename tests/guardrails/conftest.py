from __future__ import annotations

import pytest

from api_fixtures import *  # noqa: F403
from rai_gateway.guardrails.configuration import GuardrailConfigurationService
from rai_gateway.models.guardrails import GuardrailConfiguration
from runtime_enforcement_fixtures import *  # noqa: F403


@pytest.fixture()
def enable(db_session):
    """Turn a template on; organization settings are removed again after the test."""

    def _enable(key, mode="ENFORCE", system=None, **settings):
        GuardrailConfigurationService(db_session).save(
            key,
            mode=mode,
            overrides=settings,
            ai_system_id=system.id if system is not None else None,
            actor="tester",
            actor_role="ORGANIZATION_ADMIN",
        )

    yield _enable
    db_session.rollback()
    db_session.query(GuardrailConfiguration).delete()
    db_session.commit()
