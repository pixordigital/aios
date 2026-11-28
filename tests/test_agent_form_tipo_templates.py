"""Tipo dropdown loads each role's real blueprint prompt, not the generic one."""

from datetime import datetime, timedelta, timezone

import jwt
import pytest
from jinja2.utils import htmlsafe_json_dumps

from aios.config import settings
from aios.dashboard.app import AGENT_TYPES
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
async def test_tipo_dropdown_maps_every_role_to_its_blueprint(async_client, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    page = await async_client.get("/dashboard/agents/new")
    assert page.status_code == 200
    for t in AGENT_TYPES:
        if t == "custom":
            assert 'AGENT_TYPE_TO_TEMPLATE["custom"] = "custom-structured"' in page.text
            continue
        assert t in TEMPLATES
        assert f'AGENT_TYPE_TO_TEMPLATE["{t}"] = "{t}"' in page.text
        assert htmlsafe_json_dumps(TEMPLATES[t]["system_prompt"]) in page.text
