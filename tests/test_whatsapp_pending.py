"""list_unanswered_whatsapp — newest-message-per-conversation logic."""

from datetime import datetime, timezone

import pytest

from aios.db.models import ChannelConnection, Conversation, Message
from aios.tools.whatsapp_pending import ListUnansweredWhatsAppTool


def _at(minute: int) -> datetime:
    return datetime(2026, 1, 1, 12, 0, minute, tzinfo=timezone.utc)


async def _seed(test_session, test_org):
    conn = ChannelConnection(
        org_id=test_org.id,
        channel_type="evolution",
        label="inst",
        config={"instance": "inst-1"},
        is_active=True,
    )
    test_session.add(conn)
    await test_session.flush()

    conv_a = Conversation(
        channel_connection_id=conn.id,
        external_id="5511000000001",
        channel="evolution",
        org_id=test_org.id,
    )
    conv_b = Conversation(
        channel_connection_id=conn.id,
        external_id="5511000000002",
        channel="evolution",
        org_id=test_org.id,
    )
    test_session.add(conv_a)
    test_session.add(conv_b)
    await test_session.flush()

    def _msg(conv, role, content, minute, org_id):
        return Message(
            conversation_id=conv.id,
            org_id=org_id,
            role=role,
            content=content,
            created_at=_at(minute),
            extra_data={"instance": "inst-1", "from_number": "5511000000002" if conv.external_id.endswith("0002") else "5511000000001"},
        )

    test_session.add(_msg(conv_a, "user", "oi", 0, test_org.id))
    test_session.add(_msg(conv_a, "assistant", "claro", 5, test_org.id))
    test_session.add(_msg(conv_b, "assistant", "bom dia", 0, test_org.id))
    test_session.add(_msg(conv_b, "user", "quero preço", 5, test_org.id))
    await test_session.commit()
    return conv_b


@pytest.mark.asyncio
async def test_only_conversations_with_user_last_are_listed(
    test_db_session, test_org, test_session
):
    conv_b = await _seed(test_session, test_org)
    tool = ListUnansweredWhatsAppTool()
    tool._org_id = test_org.id
    out = await tool.run(limit=10)
    assert out["ok"] is True
    assert out["count"] == 1
    item = out["items"][0]
    assert item["contact"] == conv_b.external_id
    assert item["text"] == "quero preço"
    assert item["instance"] == "inst-1"
