"""Automatic Evolution provider switching (Baileys <-> Meta Cloud API)."""

from types import SimpleNamespace

import pytest

from aios.core.whatsapp import provider_switch
from aios.db.models import ChannelConnection


class TestTargetProvider:
    def test_baileys_high_score_goes_meta(self):
        assert provider_switch.target_provider("baileys", 60, False) == "meta"

    def test_baileys_low_score_stays_baileys(self):
        assert provider_switch.target_provider("baileys", 10, False) == "baileys"

    def test_meta_low_score_goes_back_baileys(self):
        assert provider_switch.target_provider("meta", 10, True) == "baileys"

    def test_meta_without_baileys_instance_stays_meta(self):
        # No baileys pairing recorded: must not assume we can go back.
        assert provider_switch.target_provider("meta", 0, False) == "meta"

    def test_meta_high_score_stays_meta(self):
        assert provider_switch.target_provider("meta", 80, True) == "meta"


def _row(config):
    return SimpleNamespace(config=config)


def _monkeypatch_secrets(monkeypatch):
    monkeypatch.setattr("aios.core.secrets.decrypt_channel_config", lambda c: c)
    monkeypatch.setattr("aios.core.secrets.encrypt_channel_config", lambda c: c)


def _fake_reconcile(monkeypatch, instance):
    async def fake(self):
        return {"ok": True, "instance": instance, "action": "ready", "message": "ok"}
    monkeypatch.setattr(
        "aios.channels.evolution.EvolutionChannel.reconcile_provider", fake
    )


class TestSwitchChannelProvider:
    @pytest.mark.asyncio
    async def test_baileys_to_meta(self, monkeypatch):
        _monkeypatch_secrets(monkeypatch)
        _fake_reconcile(monkeypatch, "base-meta")
        row = _row({
            "server_url": "http://evolution:8080", "api_key": "k",
            "instance": "base", "provider": "baileys",
            "meta_token": "t", "meta_phone_id": "n", "meta_waba_id": "w",
        })
        res = await provider_switch.switch_channel_provider(row, "meta")
        assert res["ok"] is True, res
        assert row.config["provider"] == "meta"
        assert row.config["instance"] == "base-meta"
        assert row.config["baileys_instance"] == "base"

    @pytest.mark.asyncio
    async def test_meta_without_credentials_blocked(self, monkeypatch):
        _monkeypatch_secrets(monkeypatch)
        row = _row({
            "server_url": "http://evolution:8080", "api_key": "k",
            "instance": "base", "provider": "baileys",
        })
        res = await provider_switch.switch_channel_provider(row, "meta")
        assert res["ok"] is False
        assert res["action"] == "add_credentials"

    @pytest.mark.asyncio
    async def test_meta_to_baileys_needs_baileys_instance(self, monkeypatch):
        _monkeypatch_secrets(monkeypatch)
        row = _row({"instance": "base-meta", "provider": "meta"})
        res = await provider_switch.switch_channel_provider(row, "baileys")
        assert res["ok"] is False
        assert res["action"] == "error"

    @pytest.mark.asyncio
    async def test_meta_to_baileys_with_baileys_instance(self, monkeypatch):
        _monkeypatch_secrets(monkeypatch)
        _fake_reconcile(monkeypatch, "base")
        row = _row({
            "instance": "base-meta", "provider": "meta", "baileys_instance": "base",
        })
        res = await provider_switch.switch_channel_provider(row, "baileys")
        assert res["ok"] is True, res
        assert row.config["provider"] == "baileys"
        assert row.config["instance"] == "base"

    @pytest.mark.asyncio
    async def test_switch_to_same_provider_is_noop(self, monkeypatch):
        _monkeypatch_secrets(monkeypatch)
        row = _row({"instance": "base", "provider": "baileys"})
        res = await provider_switch.switch_channel_provider(row, "baileys")
        assert res["ok"] is True
        assert res["action"] == "ready"


class TestEvaluateProviderSwitches:
    @pytest.mark.asyncio
    async def test_high_risk_flips_baileys_to_meta(
        self, test_db_session, test_org, monkeypatch
    ):
        async def fake_score(org_id, instance):
            return 60
        monkeypatch.setattr(provider_switch, "_risk_score", fake_score)
        calls = []

        async def fake_switch(row, target):
            calls.append(target)
            return {"ok": True, "action": "ready", "instance": target, "message": "m"}

        monkeypatch.setattr(provider_switch, "switch_channel_provider", fake_switch)

        chan = ChannelConnection(
            org_id=test_org.id, channel_type="evolution", label="w",
            config={"instance": "base", "provider": "baileys",
                    "server_url": "http://evolution:8080", "api_key": "k"},
            is_active=True,
        )
        test_db_session.add(chan)
        await test_db_session.commit()

        actions = await provider_switch.evaluate_provider_switches(test_org.id)
        assert len(actions) == 1
        assert actions[0]["to"] == "meta"
        assert actions[0]["ok"] is True
        assert calls == ["meta"]

    @pytest.mark.asyncio
    async def test_low_risk_on_meta_channel_goes_back_baileys(
        self, test_db_session, test_org, monkeypatch
    ):
        async def fake_score(org_id, instance):
            return 5
        monkeypatch.setattr(provider_switch, "_risk_score", fake_score)

        async def fake_switch(row, target):
            return {"ok": True, "action": "ready", "instance": target, "message": "m"}

        monkeypatch.setattr(provider_switch, "switch_channel_provider", fake_switch)

        chan = ChannelConnection(
            org_id=test_org.id, channel_type="evolution", label="w",
            config={"instance": "base-meta", "provider": "meta", "baileys_instance": "base",
                    "server_url": "http://evolution:8080", "api_key": "k"},
            is_active=True,
        )
        test_db_session.add(chan)
        await test_db_session.commit()

        actions = await provider_switch.evaluate_provider_switches(test_org.id)
        assert len(actions) == 1
        assert actions[0]["from"] == "meta"
        assert actions[0]["to"] == "baileys"

    @pytest.mark.asyncio
    async def test_green_risk_no_switch(self, test_db_session, test_org, monkeypatch):
        calls = []

        async def fake_score(org_id, instance):
            return 0
        monkeypatch.setattr(provider_switch, "_risk_score", fake_score)

        async def fake_switch(row, target):
            calls.append(target)
            return {"ok": True, "action": "ready", "instance": target, "message": "m"}

        monkeypatch.setattr(provider_switch, "switch_channel_provider", fake_switch)

        chan = ChannelConnection(
            org_id=test_org.id, channel_type="evolution", label="w",
            config={"instance": "base", "provider": "baileys",
                    "server_url": "http://evolution:8080", "api_key": "k"},
            is_active=True,
        )
        test_db_session.add(chan)
        await test_db_session.commit()

        actions = await provider_switch.evaluate_provider_switches(test_org.id)
        assert actions == []
        assert calls == []



class TestProviderToggleRoute:
    @pytest.mark.asyncio
    async def test_toggle_without_meta_credentials_redirects_with_reason(
        self, test_db_session, test_org, test_user, auth_client
    ):
        """Regression: the route rendered a template from a POST without
        response_class, so the browser got JSON-encoded HTML instead of a page."""
        from datetime import datetime, timezone

        import jwt

        from aios.config import settings
        from aios.db.models import ChannelConnection

        token = jwt.encode(
            {"sub": test_user.id, "org": test_user.org_id, "type": "access",
             "iat": datetime.now(timezone.utc)},
            settings.jwt_secret, algorithm="HS256",
        )
        auth_client.cookies.set("aios_token", token)

        chan = ChannelConnection(
            org_id=test_org.id, channel_type="evolution", label="w",
            config={"instance": "base", "provider": "baileys",
                    "server_url": "http://evolution:8080", "api_key": "k"},
            is_active=True,
        )
        test_db_session.add(chan)
        await test_db_session.commit()
        response = await auth_client.post(
            f"/dashboard/channels/{chan.id}/provider-toggle",
            headers={"referer": "http://test/dashboard/channels"},
            follow_redirects=False,
        )
        assert response.status_code == 303
        # Goes to the channel form (where the Meta credentials live), not the
        # channels list, and the reason survives quoting.
        assert response.headers["location"].startswith(
            f"/dashboard/channels/{chan.id}/edit?error="
        )
        assert "Meta" in response.headers["location"]

    @pytest.mark.asyncio
    async def test_toggle_success_returns_to_referring_page(
        self, test_db_session, test_org, test_user, auth_client, monkeypatch
    ):
        from datetime import datetime, timezone

        import jwt

        from aios.config import settings
        from aios.core.whatsapp import provider_switch
        from aios.db.models import ChannelConnection

        token = jwt.encode(
            {"sub": test_user.id, "org": test_user.org_id, "type": "access",
             "iat": datetime.now(timezone.utc)},
            settings.jwt_secret, algorithm="HS256",
        )
        auth_client.cookies.set("aios_token", token)
        chan = ChannelConnection(
            org_id=test_org.id, channel_type="evolution", label="w",
            config={"instance": "base", "provider": "baileys"},
            is_active=True,
        )
        test_db_session.add(chan)
        await test_db_session.commit()

        async def fake_switch(row, target):
            return {"ok": True, "action": "ready", "instance": "base-meta", "message": "pronta"}

        monkeypatch.setattr(provider_switch, "switch_channel_provider", fake_switch)
        response = await auth_client.post(
            f"/dashboard/channels/{chan.id}/provider-toggle",
            headers={"referer": "http://test/dashboard/whatsapp"},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers["location"] == "/dashboard/whatsapp?msg=pronta"
