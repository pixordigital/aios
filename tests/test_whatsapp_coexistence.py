"""WhatsApp coexistence: owner-on-phone takeover + handoff-back trigger."""

from aios.core.handover import apply_inbound_handover, get_handover, set_handover


class FakeConv:
    def __init__(self, extra=None):
        self.extra_data = extra if extra is not None else {}


def test_handover_default_is_bot():
    conv = FakeConv()
    assert get_handover(conv) == {"status": "bot"}


def test_set_handover_take_and_return():
    conv = FakeConv()
    set_handover(conv, "human", human_id="u1")
    h = get_handover(conv)
    assert h["status"] == "human"
    assert h["human_id"] == "u1"
    assert h["at"]
    set_handover(conv, "bot")
    h = get_handover(conv)
    assert h == {"status": "bot", "human_id": None, "at": None}


def test_owner_message_takes_over_and_skips_agent():
    conv = FakeConv()
    skip = apply_inbound_handover(conv, own_number="5511", contact="5511", text="oi")
    assert skip is True
    assert get_handover(conv)["status"] == "human"


def test_owner_message_while_human_still_skips():
    conv = FakeConv()
    apply_inbound_handover(conv, own_number="5511", contact="5511", text="oi")
    skip = apply_inbound_handover(conv, own_number="5511", contact="5511", text="mais um")
    assert skip is True
    assert get_handover(conv)["status"] == "human"


def test_customer_message_while_human_skips():
    conv = FakeConv()
    apply_inbound_handover(conv, own_number="5511", contact="5511", text="oi")
    skip = apply_inbound_handover(conv, own_number="5511", contact="5599", text="oi do cliente")
    assert skip is True


def test_return_trigger_hands_back_and_does_not_skip():
    conv = FakeConv()
    apply_inbound_handover(conv, own_number="5511", contact="5511", text="oi")
    skip = apply_inbound_handover(conv, own_number="5511", contact="5511", text="volta pro bot")
    assert skip is False
    assert get_handover(conv)["status"] == "bot"


def test_normal_customer_message_while_bot_does_not_skip():
    conv = FakeConv()
    skip = apply_inbound_handover(conv, own_number="5511", contact="5599", text="oi")
    assert skip is False
    assert get_handover(conv)["status"] == "bot"


def test_return_trigger_in_bot_mode_runs_agent():
    conv = FakeConv()
    skip = apply_inbound_handover(conv, own_number="5511", contact="5511", text="volta pro bot")
    assert skip is False


def test_get_own_number_reads_config_keys():
    from aios.core.whatsapp_guard import get_own_number

    class Conn:
        def __init__(self, cfg):
            self.config = cfg

    assert get_own_number(Conn({"number": "+5511999"})) == "+5511999"
    assert get_own_number(Conn({"meta_phone_id": "5511@x"})) == "5511@x"
    assert get_own_number(Conn({})) == ""
    assert get_own_number(None) == ""


def test_is_handover_return():
    from aios.core.whatsapp_guard import is_handover_return

    assert is_handover_return("volta pro bot")
    assert is_handover_return("DEIXA COM O AGENTE")
    assert not is_handover_return("oi tudo bem")
