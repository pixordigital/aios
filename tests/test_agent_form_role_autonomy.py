"""Autonomy card on the agent form adapts to the selected role."""

import json
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from aios.config import settings
from aios.templates import TEMPLATES


def _cookie_for(user):
    return jwt.encode(
        {
            "sub": user.id,
            "org": user.org_id,
            "type": "access",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(hours=1),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


@pytest.mark.asyncio(loop_scope="function")
async def test_role_governance_is_injected_into_autonomy_card(async_client, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    page = await async_client.get("/dashboard/agents/new?type=pricing_guardian")
    assert page.status_code == 200
    assert 'id="autonomy-title"' in page.text
    assert 'id="autonomy-field-trials"' in page.text
    assert 'id="autonomy-field-discount"' in page.text
    assert 'id="autonomy-status"' in page.text
    assert "applyRoleAutonomy(agentType, true)" in page.text
    assert "'fields':['max_trials','discount']" in page.text
    assert "'fields':[]" in page.text
    assert "'manager_dev':'engineering'" in page.text
    assert "Sem aprovação de preço ou desconto." in page.text
    assert "'closer':'closing'" in page.text
    assert "Teto de desconto (%)" in page.text
    assert "Trava de desconto" in page.text
    expected = json.dumps(TEMPLATES["pricing_guardian"]["governance_config"], sort_keys=True)
    assert f'"pricing_guardian": {expected}' in page.text
